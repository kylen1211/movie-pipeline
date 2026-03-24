from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
import shutil
import time
from pathlib import Path
from typing import Callable, Protocol, cast

from movie_pipeline.core.events import append_event
from movie_pipeline.core.hashing import file_sha256
from movie_pipeline.core.log import get_logger
from movie_pipeline.core.paths import get_artifacts_dir, get_run_dir
from movie_pipeline.core.result import write_result
from movie_pipeline.core.schema import validate_manifest

JsonDict = dict[str, object]


class _ProbeData(Protocol):
    duration_sec: float
    width: int
    height: int
    video_codec: str | None
    audio_codec: str | None
    sample_rate: int | None
    channels: int | None


class _ToolVersionsData(Protocol):
    ffmpeg: str
    ffprobe: str
    hostname: str


class _OutputPlanData(Protocol):
    width: int
    height: int
    output_resolution: str
    upscaled: bool


class _RenderResultData(Protocol):
    encoder: str
    hwaccel_used: bool
    render_time_sec: float
    ffmpeg_cmd: str
    ffmpeg_stderr: str
    subtitles_burned: bool


class _QcResultData(Protocol):
    report: JsonDict
    overall: str
    failed_checks: list[str]
    output_duration_sec: float
    duration_drift_sec: float
    integrated_lufs: float
    true_peak_dbtp: float
    loudness_range_lu: float


class _ProbeExc(Protocol):
    stderr: str


class _ComposeExc(Protocol):
    return_code: int
    stderr: str
    ffmpeg_cmd: str


class _QcExc(Protocol):
    stderr: str


_probe_module = importlib.import_module("lib.probe")
_compose_module = importlib.import_module("lib.compose")
_qc_module = importlib.import_module("lib.qc")

ProbeError = cast(type[Exception], getattr(_probe_module, "ProbeError"))
probe_media = cast(Callable[[Path], _ProbeData], getattr(_probe_module, "probe_media"))
read_tool_versions = cast(
    Callable[[], _ToolVersionsData],
    getattr(_probe_module, "read_tool_versions"),
)

ComposeError = cast(type[Exception], getattr(_compose_module, "ComposeError"))
build_output_plan = cast(
    Callable[..., _OutputPlanData],
    getattr(_compose_module, "build_output_plan"),
)
render_video = cast(
    Callable[..., _RenderResultData],
    getattr(_compose_module, "render_video"),
)
render_video_edl = cast(
    Callable[..., _RenderResultData],
    getattr(_compose_module, "render_video_edl"),
)
load_edl_clips = cast(
    Callable[..., tuple[list[object], float]],
    getattr(_compose_module, "load_edl_clips"),
)

QcError = cast(type[Exception], getattr(_qc_module, "QcError"))
run_qc = cast(Callable[..., _QcResultData], getattr(_qc_module, "run_qc"))

MODULE_NAME = "17-render"
MODULE_VERSION = "0.1.0"
ALGO_REV = 1

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_UNRECOVERABLE = 30


class RenderFailure(RuntimeError):
    code: str
    tier: str
    message: str
    details: JsonDict

    def __init__(
        self,
        *,
        code: str,
        tier: str,
        message: str,
        details: JsonDict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.tier = tier
        self.message = message
        self.details = details or {}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=MODULE_NAME)
    _ = parser.add_argument("--input-manifest", required=True)
    _ = parser.add_argument("--output-dir", required=True)
    _ = parser.add_argument("--run-id", required=True)
    _ = parser.add_argument("--resume", action="store_true")
    _ = parser.add_argument("--force", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    start_ts = time.perf_counter()
    parser = build_parser()
    args = parser.parse_args(argv)
    input_manifest = cast(str, args.input_manifest)
    output_dir_arg = cast(str, args.output_dir)
    run_id = cast(str, args.run_id)
    resume = cast(bool, args.resume)
    force = cast(bool, args.force)

    output_dir = Path(output_dir_arg).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    logger = _build_logger(run_id=run_id)
    logger.info("Starting %s", MODULE_NAME)
    append_event(run_id, {"event": "module_start", "module": MODULE_NAME})

    run_dir = get_run_dir(run_id)
    expected_output = get_artifacts_dir(run_id) / MODULE_NAME
    if output_dir != expected_output:
        logger.warning("output-dir differs from canonical artifacts path: %s", expected_output)
    run_dir.mkdir(parents=True, exist_ok=True)

    manifest: JsonDict = {}
    manifest_path = Path(input_manifest).expanduser().resolve()
    try:
        manifest = _load_manifest(manifest_path)
        if force:
            _clean_outputs(output_dir)
        result = _execute(manifest=manifest, output_dir=output_dir, resume=resume, logger=logger)
        processing_time = time.perf_counter() - start_ts
        result["processing_time_sec"] = round(processing_time, 3)
        _ = write_result(output_dir, result)
        logger.info("%s completed", MODULE_NAME)
        return EXIT_SUCCESS
    except RenderFailure as exc:
        processing_time = time.perf_counter() - start_ts
        logger.error("%s failed: %s", exc.code, exc.message)
        failure_result = _build_failure_result(
            manifest=manifest,
            run_id=run_id,
            processing_time=processing_time,
            code=exc.code,
            tier=exc.tier,
            message=exc.message,
            details=exc.details,
        )
        _ = write_result(output_dir, failure_result)
        return _tier_to_exit_code(exc.tier)
    except Exception as exc:
        processing_time = time.perf_counter() - start_ts
        logger.exception("Unexpected error in %s: %s", MODULE_NAME, exc)
        failure_result = _build_failure_result(
            manifest=manifest,
            run_id=run_id,
            processing_time=processing_time,
            code="RENDER_UNEXPECTED",
            tier="unrecoverable",
            message=f"Unexpected error: {exc}",
            details={"error_type": type(exc).__name__},
        )
        _ = write_result(output_dir, failure_result)
        return EXIT_UNRECOVERABLE


def _execute(
    *, manifest: JsonDict, output_dir: Path, resume: bool, logger: logging.Logger
) -> JsonDict:
    _validate_manifest_contract(manifest)

    run_id = str(manifest.get("run_id", ""))
    attempt = _as_int(manifest.get("attempt"), default=1)
    params = _as_dict(manifest.get("params"))
    run_dir = get_run_dir(run_id)

    proxy_item = _find_input(manifest, role="proxy_video")
    voice_item = _find_input(manifest, role="voiceover_audio")
    mixed_item = _find_optional_input(manifest, role="mixed_audio")
    edl_item = _find_optional_input(manifest, role="edl_timeline")
    subtitle_ass_item = _find_optional_input(manifest, role="subtitles_ass")
    subtitle_srt_item = _find_optional_input(manifest, role="subtitles_srt")
    if subtitle_srt_item is None:
        subtitle_srt_item = _find_optional_input(manifest, role="subtitle_srt")

    proxy_rel = cast(str, proxy_item["path"])
    voice_rel = cast(str, voice_item["path"])
    proxy_path = (run_dir / proxy_rel).resolve()
    voice_path = (run_dir / voice_rel).resolve()

    # mixed_audio: 已包含原声+旁白混音+loudnorm, 优先级高于 voiceover_audio — Jimi
    mixed_path: Path | None = None
    use_mixed_audio = False
    if mixed_item is not None:
        mixed_rel = cast(str, mixed_item["path"])
        mixed_candidate = (run_dir / mixed_rel).resolve()
        if mixed_candidate.exists() and mixed_candidate.is_file():
            mixed_path = mixed_candidate
            use_mixed_audio = True
            logger.info("mixed_audio found: %s — using pre-mixed audio", mixed_rel)
        else:
            logger.warning(
                "mixed_audio declared but file missing: %s — falling back to voiceover_audio",
                mixed_rel,
            )

    edl_path: Path | None = None
    if edl_item is not None:
        edl_rel = cast(str, edl_item["path"])
        edl_candidate = (run_dir / edl_rel).resolve()
        if edl_candidate.exists() and edl_candidate.is_file():
            edl_path = edl_candidate
            logger.info("EDL timeline found: %s — using v2 render path", edl_rel)
        else:
            logger.warning(
                "edl_timeline declared but file missing: %s — falling back to v1", edl_rel
            )

    subtitle_path: Path | None = None
    subtitle_format = "none"
    if subtitle_ass_item is not None:
        ass_rel = cast(str, subtitle_ass_item["path"])
        ass_candidate = (run_dir / ass_rel).resolve()
        if ass_candidate.exists() and ass_candidate.is_file():
            subtitle_path = ass_candidate
            subtitle_format = "ass"
            logger.info("Subtitle burn-in (ASS): %s", ass_rel)
        else:
            logger.warning("subtitles_ass declared but file missing: %s", ass_rel)
    if subtitle_path is None and subtitle_srt_item is not None:
        srt_rel = cast(str, subtitle_srt_item["path"])
        srt_candidate = (run_dir / srt_rel).resolve()
        if srt_candidate.exists() and srt_candidate.is_file():
            subtitle_path = srt_candidate
            subtitle_format = "srt"
            logger.info("Subtitle burn-in (SRT): %s", srt_rel)
        else:
            logger.warning("subtitles_srt declared but file missing: %s", srt_rel)

    # Allow params to override the auto-detected subtitle format — Jimi
    subtitle_format_override = _as_str(params.get("subtitles_format"), default="")
    if subtitle_format_override:
        subtitle_format = subtitle_format_override

    _ensure_input_exists(role="proxy_video", path=proxy_path, display_path=proxy_rel)
    _ensure_input_exists(role="voiceover_audio", path=voice_path, display_path=voice_rel)

    audio_input_path: Path = voice_path
    audio_input_rel: str = voice_rel
    audio_input_role: str = "voiceover_audio"
    if use_mixed_audio and mixed_path is not None:
        audio_input_path = mixed_path
        audio_input_rel = cast(str, mixed_item["path"]) if mixed_item else voice_rel
        audio_input_role = "mixed_audio"

    _ensure_disk_space(output_dir=output_dir, video_path=proxy_path, audio_path=audio_input_path)

    try:
        video_probe = probe_media(proxy_path)
    except ProbeError as exc:
        probe_exc = cast(_ProbeExc, cast(object, exc))
        raise RenderFailure(
            code="RENDER_INPUT_CORRUPT",
            tier="unrecoverable",
            message=f"Input file corrupt or unreadable: {proxy_rel}",
            details={"role": "proxy_video", "stderr": probe_exc.stderr},
        ) from exc
    try:
        audio_probe = probe_media(audio_input_path)
    except ProbeError as exc:
        probe_exc = cast(_ProbeExc, cast(object, exc))
        raise RenderFailure(
            code="RENDER_INPUT_CORRUPT",
            tier="unrecoverable",
            message=f"Input file corrupt or unreadable: {audio_input_rel}",
            details={"role": audio_input_role, "stderr": probe_exc.stderr},
        ) from exc

    output_resolution = _as_str(params.get("output_resolution"), default="1080p")
    allow_upscale = _as_bool(params.get("allow_upscale"), default=True)
    output_fps = _as_int(params.get("output_fps"), default=30)
    video_bitrate_kbps = _as_int(params.get("video_bitrate_kbps"), default=8000)
    audio_bitrate_kbps = _as_int(params.get("audio_bitrate_kbps"), default=192)
    target_loudness_lufs = _as_float(params.get("target_loudness_lufs"), default=-14.0)
    no_hwaccel = _as_bool(params.get("no_hwaccel"), default=False)

    try:
        output_plan = build_output_plan(
            source_width=video_probe.width,
            source_height=video_probe.height,
            output_resolution=output_resolution,
            allow_upscale=allow_upscale,
        )
    except ValueError as exc:
        raise RenderFailure(
            code="RENDER_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {exc}",
            details={"validation_error": str(exc)},
        ) from exc

    edl_clips: list[object] | None = None
    edl_duration_sec: float = 0.0
    use_edl = False
    if edl_path is not None:
        try:
            edl_clips, edl_duration_sec = load_edl_clips(edl_path)
            use_edl = True
            logger.info("EDL loaded: %d clips, duration=%.3fs", len(edl_clips), edl_duration_sec)
        except ComposeError as exc:
            compose_exc = cast(_ComposeExc, cast(object, exc))
            logger.warning("EDL load failed (%s), falling back to v1 render", compose_exc.stderr)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            logger.warning("EDL parse error (%s), falling back to v1 render", exc)

    _MAX_TPAD_SAFETY_SEC = 3.0
    if use_edl and audio_probe.duration_sec > edl_duration_sec + 0.5:
        overflow = round(audio_probe.duration_sec - edl_duration_sec, 3)
        if overflow <= _MAX_TPAD_SAFETY_SEC:
            logger.warning(
                "Audio %.3fs exceeds EDL %.3fs by %.3fs (<=%.1fs) — "
                "extending render duration as safety net",
                audio_probe.duration_sec,
                edl_duration_sec,
                overflow,
                _MAX_TPAD_SAFETY_SEC,
            )
            edl_duration_sec = round(audio_probe.duration_sec, 3)
        else:
            logger.warning(
                "Audio %.3fs exceeds EDL %.3fs by %.3fs (>%.1fs safety limit) — "
                "upstream issue, rendering at EDL duration",
                audio_probe.duration_sec,
                edl_duration_sec,
                overflow,
                _MAX_TPAD_SAFETY_SEC,
            )

    expected_duration_sec = edl_duration_sec if use_edl else video_probe.duration_sec

    final_video_path = output_dir / "final.mp4"
    qc_report_path = output_dir / "qc-report.json"
    render_result: _RenderResultData | None = None

    resume_hit = (
        resume
        and final_video_path.exists()
        and final_video_path.is_file()
        and _is_probe_readable(final_video_path)
    )
    if resume_hit:
        logger.info("Resume hit: reusing final.mp4 and rerunning QC")
    elif use_edl and edl_clips is not None:
        try:
            render_result = render_video_edl(
                video_input=proxy_path,
                audio_input=audio_input_path,
                output_path=final_video_path,
                plan=output_plan,
                clips=edl_clips,
                edl_duration_sec=edl_duration_sec,
                audio_duration_sec=audio_probe.duration_sec,
                output_fps=output_fps,
                video_bitrate_kbps=video_bitrate_kbps,
                audio_bitrate_kbps=audio_bitrate_kbps,
                allow_hwaccel=not no_hwaccel,
                subtitle_path=subtitle_path,
                audio_pre_mixed=use_mixed_audio,
            )
        except ComposeError as exc:
            compose_exc = cast(_ComposeExc, cast(object, exc))
            raise RenderFailure(
                code="RENDER_FFMPEG_FAILED",
                tier="retryable",
                message=f"FFmpeg EDL render failed (exit {compose_exc.return_code})",
                details={
                    "return_code": compose_exc.return_code,
                    "stderr": compose_exc.stderr,
                    "ffmpeg_cmd": compose_exc.ffmpeg_cmd,
                    "render_mode": "edl_v2",
                },
            ) from exc
    else:
        try:
            render_result = render_video(
                video_input=proxy_path,
                audio_input=audio_input_path,
                output_path=final_video_path,
                plan=output_plan,
                video_duration_sec=video_probe.duration_sec,
                audio_duration_sec=audio_probe.duration_sec,
                output_fps=output_fps,
                video_bitrate_kbps=video_bitrate_kbps,
                audio_bitrate_kbps=audio_bitrate_kbps,
                allow_hwaccel=not no_hwaccel,
                subtitle_path=subtitle_path,
                audio_pre_mixed=use_mixed_audio,
            )
        except ComposeError as exc:
            compose_exc = cast(_ComposeExc, cast(object, exc))
            raise RenderFailure(
                code="RENDER_FFMPEG_FAILED",
                tier="retryable",
                message=f"FFmpeg render failed (exit {compose_exc.return_code})",
                details={
                    "return_code": compose_exc.return_code,
                    "stderr": compose_exc.stderr,
                    "ffmpeg_cmd": compose_exc.ffmpeg_cmd,
                },
            ) from exc

    if not final_video_path.exists() or not final_video_path.is_file():
        raise RenderFailure(
            code="RENDER_FFMPEG_FAILED",
            tier="retryable",
            message="FFmpeg render failed (exit 1)",
            details={"return_code": 1, "stderr": "final.mp4 not created", "ffmpeg_cmd": ""},
        )

    if render_result is None:
        try:
            output_probe = probe_media(final_video_path)
        except ProbeError as exc:
            probe_exc = cast(_ProbeExc, cast(object, exc))
            raise RenderFailure(
                code="RENDER_INPUT_CORRUPT",
                tier="unrecoverable",
                message=f"Input file corrupt or unreadable: {final_video_path}",
                details={"role": "final_video", "stderr": probe_exc.stderr},
            ) from exc
        encoder = output_probe.video_codec or "unknown"
        hwaccel_used = False
        render_time_sec = 0.0
        ffmpeg_cmd = ""
        ffmpeg_stderr = ""
        subtitles_burned = False
    else:
        encoder = render_result.encoder
        hwaccel_used = render_result.hwaccel_used
        render_time_sec = render_result.render_time_sec
        ffmpeg_cmd = render_result.ffmpeg_cmd
        ffmpeg_stderr = render_result.ffmpeg_stderr
        subtitles_burned = render_result.subtitles_burned
        if subtitle_path is not None and not subtitles_burned:
            logger.warning(
                "Subtitle burn-in skipped: subtitles filter unavailable (libass missing)"
            )

    edl_json: JsonDict | None = None
    if edl_path is not None and edl_path.exists():
        try:
            with edl_path.open("r", encoding="utf-8") as _f:
                edl_json = cast(JsonDict, json.load(_f))
            _ensure_edl_ready_for_render(edl_json)
        except RenderFailure:
            raise
        except Exception:
            logger.warning("Failed to load EDL for clip diversity QC, skipping")

    try:
        qc = run_qc(
            output_video=final_video_path,
            expected_duration_sec=expected_duration_sec,
            target_lufs=target_loudness_lufs,
            encoder=encoder,
            render_time_sec=render_time_sec,
            edl_data=edl_json,
        )
    except QcError as exc:
        qc_exc = cast(_QcExc, cast(object, exc))
        raise RenderFailure(
            code="RENDER_QC_FAILED",
            tier="unrecoverable",
            message="QC checks failed: playable,duration,loudness",
            details={
                "qc_report_path": "qc-report.json",
                "failed_checks": ["playable", "duration", "loudness"],
                "stderr": qc_exc.stderr,
            },
        ) from exc

    if qc.failed_checks == ["stream_sync"] and hwaccel_used:
        logger.warning(
            "Hardware render failed stream_sync QC; retrying with libx264 for stable tail frames"
        )
        retry_result = _rerender_without_hwaccel(
            use_edl=use_edl,
            video_input=proxy_path,
            audio_input=audio_input_path,
            output_path=final_video_path,
            plan=output_plan,
            edl_clips=edl_clips,
            edl_duration_sec=edl_duration_sec,
            video_duration_sec=video_probe.duration_sec,
            audio_duration_sec=audio_probe.duration_sec,
            output_fps=output_fps,
            video_bitrate_kbps=video_bitrate_kbps,
            audio_bitrate_kbps=audio_bitrate_kbps,
            subtitle_path=subtitle_path,
            audio_pre_mixed=use_mixed_audio,
        )
        encoder = retry_result.encoder
        hwaccel_used = retry_result.hwaccel_used
        render_time_sec = retry_result.render_time_sec
        ffmpeg_cmd = retry_result.ffmpeg_cmd
        ffmpeg_stderr = retry_result.ffmpeg_stderr
        subtitles_burned = retry_result.subtitles_burned
        try:
            qc = run_qc(
                output_video=final_video_path,
                expected_duration_sec=expected_duration_sec,
                target_lufs=target_loudness_lufs,
                encoder=encoder,
                render_time_sec=render_time_sec,
                edl_data=edl_json,
            )
        except QcError as exc:
            qc_exc = cast(_QcExc, cast(object, exc))
            raise RenderFailure(
                code="RENDER_QC_FAILED",
                tier="unrecoverable",
                message="QC checks failed: playable,duration,loudness",
                details={
                    "qc_report_path": "qc-report.json",
                    "failed_checks": ["playable", "duration", "loudness"],
                    "stderr": qc_exc.stderr,
                },
            ) from exc

    _write_json(qc_report_path, qc.report)

    final_sha = file_sha256(final_video_path)
    qc_sha = file_sha256(qc_report_path)
    outputs: list[JsonDict] = [
        {"role": "final_video", "path": "final.mp4", "sha256": final_sha},
        {"role": "qc_report", "path": "qc-report.json", "sha256": qc_sha},
    ]

    render_mode = "edl_v2" if use_edl else "v1"
    metrics: JsonDict = {
        "render_mode": render_mode,
        "audio_source": audio_input_role,
        "input_video_duration_sec": video_probe.duration_sec,
        "input_audio_duration_sec": audio_probe.duration_sec,
        "expected_duration_sec": expected_duration_sec,
        "output_duration_sec": qc.output_duration_sec,
        "duration_drift_sec": qc.duration_drift_sec,
        "output_resolution": output_plan.output_resolution,
        "output_fps": output_fps,
        "video_bitrate_kbps": video_bitrate_kbps,
        "audio_bitrate_kbps": audio_bitrate_kbps,
        "file_size_bytes": final_video_path.stat().st_size,
        "render_time_sec": render_time_sec,
        "hwaccel_used": hwaccel_used,
        "upscaled": output_plan.upscaled,
        "loudness_lufs": qc.integrated_lufs,
        "true_peak_dbtp": qc.true_peak_dbtp,
        "qc_overall": qc.overall,
        "subtitles_burned": subtitles_burned,
        "subtitles_format": subtitle_format,
    }
    if use_edl:
        metrics["edl_clip_count"] = len(edl_clips) if edl_clips is not None else 0
        metrics["edl_duration_sec"] = edl_duration_sec
    if ffmpeg_cmd:
        metrics["ffmpeg_cmd"] = ffmpeg_cmd
    if ffmpeg_stderr:
        metrics["ffmpeg_log_excerpt"] = ffmpeg_stderr[-1000:]

    versions = read_tool_versions()
    provenance: JsonDict = {
        "tool_versions": {"ffmpeg": versions.ffmpeg, "ffprobe": versions.ffprobe},
        "contracts_version": str(manifest.get("schema_version", "1.0")),
        "hostname": versions.hostname,
    }

    result: JsonDict = {
        "schema_version": "1.0",
        "ok": qc.overall == "pass",
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": run_id,
        "attempt": attempt,
        "inputs_hash": _manifest_inputs_hash(manifest),
        "outputs": outputs,
        "metrics": metrics,
        "provenance": provenance,
        "error": None,
    }

    if qc.overall != "pass":
        failed_items = ",".join(qc.failed_checks)
        result["ok"] = False
        result["error"] = {
            "code": "RENDER_QC_FAILED",
            "tier": "unrecoverable",
            "message": f"QC checks failed: {failed_items}",
            "details": {
                "qc_report_path": "qc-report.json",
                "failed_checks": qc.failed_checks,
            },
        }
        raise RenderFailure(
            code="RENDER_QC_FAILED",
            tier="unrecoverable",
            message=f"QC checks failed: {failed_items}",
            details={"qc_report_path": "qc-report.json", "failed_checks": qc.failed_checks},
        )

    return result


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if str(manifest.get("module_name", "")) != MODULE_NAME:
        reason = f"module_name must be {MODULE_NAME}"
        raise RenderFailure(
            code="RENDER_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {reason}",
            details={"validation_error": reason},
        )


def _ensure_edl_ready_for_render(edl_data: JsonDict) -> None:
    validation = (
        cast(JsonDict, edl_data.get("validation", {})) if isinstance(edl_data, dict) else {}
    )
    raw_source_overlaps = validation.get("source_overlaps", 0)
    if isinstance(raw_source_overlaps, (int, float)):
        source_overlaps = int(raw_source_overlaps)
    elif isinstance(raw_source_overlaps, str) and raw_source_overlaps.strip():
        source_overlaps = int(float(raw_source_overlaps))
    else:
        source_overlaps = 0
    if source_overlaps > 0:
        raise RenderFailure(
            code="RENDER_INVALID_EDL",
            tier="unrecoverable",
            message="EDL validation failed: source overlaps must be zero before render",
            details={"source_overlaps": source_overlaps},
        )
    if bool(edl_data.get("needs_review", False)):
        raise RenderFailure(
            code="RENDER_INVALID_EDL",
            tier="unrecoverable",
            message="EDL validation failed: needs_review must be false before render",
            details={"needs_review": True},
        )


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists() or not path.is_file():
        reason = f"manifest not found: {path}"
        raise RenderFailure(
            code="RENDER_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {reason}",
            details={"validation_error": reason},
        )
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        reason = "manifest must be a JSON object"
        raise RenderFailure(
            code="RENDER_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {reason}",
            details={"validation_error": reason},
        )
    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:
        reason = str(exc)
        raise RenderFailure(
            code="RENDER_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {reason}",
            details={"validation_error": reason},
        ) from exc
    return manifest


def _find_input(manifest: JsonDict, *, role: str) -> JsonDict:
    inputs_raw = manifest.get("inputs")
    if not isinstance(inputs_raw, list):
        reason = "inputs must be an array"
        raise RenderFailure(
            code="RENDER_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {reason}",
            details={"validation_error": reason},
        )
    for item in cast(list[object], inputs_raw):
        if isinstance(item, dict):
            item_dict = cast(JsonDict, item)
            if item_dict.get("role") != role:
                continue
            path = item_dict.get("path")
            if isinstance(path, str) and path:
                return item_dict
            reason = f"inputs role={role} missing non-empty path"
            raise RenderFailure(
                code="RENDER_INVALID_MANIFEST",
                tier="unrecoverable",
                message=f"Manifest validation failed: {reason}",
                details={"validation_error": reason},
            )
    reason = f"inputs must include role={role}"
    raise RenderFailure(
        code="RENDER_INVALID_MANIFEST",
        tier="unrecoverable",
        message=f"Manifest validation failed: {reason}",
        details={"validation_error": reason},
    )


def _find_optional_input(manifest: JsonDict, *, role: str) -> JsonDict | None:
    inputs_raw = manifest.get("inputs")
    if not isinstance(inputs_raw, list):
        return None
    for item in cast(list[object], inputs_raw):
        if isinstance(item, dict):
            item_dict = cast(JsonDict, item)
            if item_dict.get("role") != role:
                continue
            path = item_dict.get("path")
            if isinstance(path, str) and path:
                return item_dict
    return None


def _ensure_input_exists(*, role: str, path: Path, display_path: str) -> None:
    if not path.exists() or not path.is_file():
        raise RenderFailure(
            code="RENDER_INPUT_NOT_FOUND",
            tier="unrecoverable",
            message=f"Input file not found: {display_path}",
            details={"role": role, "path": display_path},
        )


def _ensure_disk_space(*, output_dir: Path, video_path: Path, audio_path: Path) -> None:
    usage = shutil.disk_usage(output_dir)
    required_bytes = (video_path.stat().st_size + audio_path.stat().st_size) * 3
    if usage.free < required_bytes:
        required_mb = round(required_bytes / (1024 * 1024), 2)
        available_mb = round(usage.free / (1024 * 1024), 2)
        raise RenderFailure(
            code="RENDER_DISK_FULL",
            tier="retryable",
            message="Insufficient disk space",
            details={"required_mb": required_mb, "available_mb": available_mb},
        )


def _clean_outputs(output_dir: Path) -> None:
    for file_name in ("final.mp4", "qc-report.json", "result.json"):
        target = output_dir / file_name
        if target.exists():
            target.unlink()


def _rerender_without_hwaccel(
    *,
    use_edl: bool,
    video_input: Path,
    audio_input: Path,
    output_path: Path,
    plan: _OutputPlanData,
    edl_clips: list[object] | None,
    edl_duration_sec: float,
    video_duration_sec: float,
    audio_duration_sec: float,
    output_fps: int,
    video_bitrate_kbps: int,
    audio_bitrate_kbps: int,
    subtitle_path: Path | None,
    audio_pre_mixed: bool,
) -> _RenderResultData:
    try:
        if use_edl:
            if edl_clips is None:
                raise RenderFailure(
                    code="RENDER_QC_FAILED",
                    tier="unrecoverable",
                    message="QC recovery failed: missing EDL clips for software rerender",
                    details={"recovery": "stream_sync_hwaccel_fallback"},
                )
            return render_video_edl(
                video_input=video_input,
                audio_input=audio_input,
                output_path=output_path,
                plan=plan,
                clips=edl_clips,
                edl_duration_sec=edl_duration_sec,
                audio_duration_sec=audio_duration_sec,
                output_fps=output_fps,
                video_bitrate_kbps=video_bitrate_kbps,
                audio_bitrate_kbps=audio_bitrate_kbps,
                allow_hwaccel=False,
                subtitle_path=subtitle_path,
                audio_pre_mixed=audio_pre_mixed,
            )
        return render_video(
            video_input=video_input,
            audio_input=audio_input,
            output_path=output_path,
            plan=plan,
            video_duration_sec=video_duration_sec,
            audio_duration_sec=audio_duration_sec,
            output_fps=output_fps,
            video_bitrate_kbps=video_bitrate_kbps,
            audio_bitrate_kbps=audio_bitrate_kbps,
            allow_hwaccel=False,
            subtitle_path=subtitle_path,
            audio_pre_mixed=audio_pre_mixed,
        )
    except ComposeError as exc:
        compose_exc = cast(_ComposeExc, cast(object, exc))
        raise RenderFailure(
            code="RENDER_FFMPEG_FAILED",
            tier="retryable",
            message=f"FFmpeg software rerender failed (exit {compose_exc.return_code})",
            details={
                "return_code": compose_exc.return_code,
                "stderr": compose_exc.stderr,
                "ffmpeg_cmd": compose_exc.ffmpeg_cmd,
                "recovery": "stream_sync_hwaccel_fallback",
            },
        ) from exc


def _manifest_inputs_hash(manifest: JsonDict) -> str:
    inputs = (
        cast(list[JsonDict], manifest.get("inputs", []))
        if isinstance(manifest.get("inputs"), list)
        else []
    )
    params = _as_dict(manifest.get("params"))
    hash_obj: JsonDict = {
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "algo_rev": ALGO_REV,
        "inputs": sorted(
            [_compute_input_fingerprint(item, manifest=manifest) for item in inputs],
            key=lambda item: (str(item.get("role", "")), str(item.get("path", ""))),
        ),
        "params": dict(
            sorted(((str(key), value) for key, value in params.items()), key=lambda x: x[0])
        ),
    }
    digest = hashlib.sha256(
        json.dumps(hash_obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    return f"sha256:{digest}"


def _compute_input_fingerprint(item: JsonDict, *, manifest: JsonDict) -> JsonDict:
    path_text = _as_str(item.get("path"), default="")
    sha256 = _as_str(item.get("sha256"), default="")
    if not sha256 and path_text:
        run_id = _as_str(manifest.get("run_id"), default="")
        candidate = Path(path_text).expanduser()
        if not candidate.is_absolute() and run_id:
            candidate = get_run_dir(run_id) / candidate
        candidate = candidate.resolve()
        if candidate.exists() and candidate.is_file():
            sha256 = file_sha256(candidate)
    return {
        "role": _as_str(item.get("role"), default=""),
        "path": path_text,
        "sha256": sha256,
    }


def _build_failure_result(
    *,
    manifest: JsonDict,
    run_id: str,
    processing_time: float,
    code: str,
    tier: str,
    message: str,
    details: JsonDict,
) -> JsonDict:
    attempt = _as_int(manifest.get("attempt"), default=1)
    result: JsonDict = {
        "schema_version": "1.0",
        "ok": False,
        "module_name": str(manifest.get("module_name", MODULE_NAME)),
        "module_version": str(manifest.get("module_version", MODULE_VERSION)),
        "run_id": str(manifest.get("run_id", run_id)),
        "attempt": attempt,
        "inputs_hash": _manifest_inputs_hash(manifest) if manifest else "",
        "outputs": _failure_outputs_snapshot(manifest=manifest),
        "metrics": {},
        "provenance": {},
        "error": {
            "code": code,
            "tier": tier,
            "message": message,
            "details": details,
        },
        "processing_time_sec": round(processing_time, 3),
    }
    return result


def _failure_outputs_snapshot(*, manifest: JsonDict) -> list[JsonDict]:
    run_id = _as_str(manifest.get("run_id"), default="")
    if not run_id:
        return []
    output_dir = get_artifacts_dir(run_id) / MODULE_NAME
    outputs: list[JsonDict] = []
    final_path = output_dir / "final.mp4"
    if final_path.exists() and final_path.is_file():
        outputs.append(
            {"role": "final_video", "path": "final.mp4", "sha256": file_sha256(final_path)}
        )
    qc_path = output_dir / "qc-report.json"
    if qc_path.exists() and qc_path.is_file():
        outputs.append(
            {"role": "qc_report", "path": "qc-report.json", "sha256": file_sha256(qc_path)}
        )
    return outputs


def _tier_to_exit_code(tier: str) -> int:
    return EXIT_RETRYABLE if tier == "retryable" else EXIT_UNRECOVERABLE


def _is_probe_readable(path: Path) -> bool:
    try:
        _ = probe_media(path)
        return True
    except ProbeError:
        return False


def _write_json(path: Path, payload: JsonDict) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str) and value:
        return value
    return default


def _as_int(value: object, *, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return default
    return default


def _as_float(value: object, *, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _as_bool(value: object, *, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes"}:
            return True
        if normalized in {"false", "0", "no"}:
            return False
    return default


def _build_logger(*, run_id: str) -> logging.Logger:
    logger = get_logger(MODULE_NAME)
    log_dir = get_run_dir(run_id) / "logs" / MODULE_NAME
    log_dir.mkdir(parents=True, exist_ok=True)
    file_path = log_dir / "run.log"
    if not _has_file_handler(logger, file_path):
        handler = logging.FileHandler(file_path, encoding="utf-8")
        formatter = logging.Formatter("[%(asctime)s] %(name)s %(levelname)s: %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


def _has_file_handler(logger: logging.Logger, file_path: Path) -> bool:
    target = str(file_path)
    for handler in logger.handlers:
        if isinstance(handler, logging.FileHandler) and handler.baseFilename == target:
            return True
    return False


if __name__ == "__main__":
    raise SystemExit(main())
