from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import cast, Callable, Protocol

from movie_pipeline.core.events import append_event
from movie_pipeline.core.hashing import file_sha256
from movie_pipeline.core.log import get_logger
from movie_pipeline.core.paths import get_artifacts_dir, get_run_dir
from movie_pipeline.core.result import write_result
from movie_pipeline.core.schema import validate_manifest

JsonDict = dict[str, object]


class _MixResultData(Protocol):
    encoder: str | None
    duration_sec: float
    sample_rate: int | None
    channels: int | None
    ffmpeg_cmd: str
    ffmpeg_stderr: str


class _LoudnormResultData(Protocol):
    measured_lufs: float
    measured_tp: float
    measured_lra: float
    pass1_data: JsonDict
    pass2_cmd: str


class _LoudnessReportData(Protocol):
    measured_lufs: float
    measured_tp_dbtp: float
    measured_lra_lu: float
    duration_sec: float
    sample_rate: int
    channels: int


class _MixExc(Protocol):
    return_code: int
    stderr: str
    ffmpeg_cmd: str


class _LoudnormExc(Protocol):
    return_code: int
    stderr: str
    ffmpeg_cmd: str


class _QcExc(Protocol):
    stderr: str


class _AudioProbeData(Protocol):
    duration_sec: float
    sample_rate: int | None
    channels: int | None
    codec_name: str | None


@dataclass(slots=True)
class _AudioProbe:
    duration_sec: float
    sample_rate: int | None
    channels: int | None
    codec_name: str | None


_mixer_module = importlib.import_module("lib.mixer")
_loudnorm_module = importlib.import_module("lib.loudnorm")
_qc_module = importlib.import_module("lib.qc")

MixError = cast(type[Exception], getattr(_mixer_module, "MixError"))
mix_audio = cast(Callable[..., _MixResultData], getattr(_mixer_module, "mix_audio"))

LoudnormError = cast(type[Exception], getattr(_loudnorm_module, "LoudnormError"))
normalize = cast(Callable[..., _LoudnormResultData], getattr(_loudnorm_module, "normalize"))

QcError = cast(type[Exception], getattr(_qc_module, "QcError"))
measure_loudness = cast(
    Callable[[Path], _LoudnessReportData], getattr(_qc_module, "measure_loudness")
)
build_audio_mix_report = cast(
    Callable[..., JsonDict], getattr(_qc_module, "build_audio_mix_report")
)

MODULE_NAME = "13-audio-design"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_UNRECOVERABLE = 30


class AudioDesignFailure(RuntimeError):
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
    except AudioDesignFailure as exc:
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
            code="AUDIO_UNEXPECTED",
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
    _ensure_ffmpeg_available()

    run_id = _as_str(manifest.get("run_id"), default="")
    attempt = _as_int(manifest.get("attempt"), default=1)
    params = _as_dict(manifest.get("params"))
    run_dir = get_run_dir(run_id)

    proxy_item = _find_input(manifest, role="proxy_audio")
    voiceover_item = _find_input(manifest, role="voiceover_audio")
    timestamps_item = _find_input(manifest, role="voiceover_timestamps")

    proxy_display_path = _as_str(proxy_item.get("path"), default="")
    voiceover_display_path = _as_str(voiceover_item.get("path"), default="")
    timestamps_display_path = _as_str(timestamps_item.get("path"), default="")

    proxy_path = _resolve_input_path(run_dir=run_dir, value=proxy_display_path)
    voiceover_path = _resolve_input_path(run_dir=run_dir, value=voiceover_display_path)
    timestamps_path = _resolve_input_path(run_dir=run_dir, value=timestamps_display_path)

    _ensure_input_exists(role="proxy_audio", path=proxy_path, display_path=proxy_display_path)
    _ensure_input_exists(
        role="voiceover_audio", path=voiceover_path, display_path=voiceover_display_path
    )
    _ensure_input_exists(
        role="voiceover_timestamps", path=timestamps_path, display_path=timestamps_display_path
    )

    _ensure_disk_space(
        output_dir=output_dir, proxy_audio_path=proxy_path, voiceover_path=voiceover_path
    )

    try:
        proxy_probe = _probe_audio(proxy_path)
    except AudioDesignFailure:
        raise
    except Exception as exc:
        raise AudioDesignFailure(
            code="AUDIO_INPUT_CORRUPT",
            tier="unrecoverable",
            message=f"Input file corrupt or unreadable: {proxy_display_path}",
            details={"role": "proxy_audio", "error": str(exc)},
        ) from exc

    try:
        voiceover_probe = _probe_audio(voiceover_path)
    except AudioDesignFailure:
        raise
    except Exception as exc:
        raise AudioDesignFailure(
            code="AUDIO_INPUT_CORRUPT",
            tier="unrecoverable",
            message=f"Input file corrupt or unreadable: {voiceover_display_path}",
            details={"role": "voiceover_audio", "error": str(exc)},
        ) from exc

    timestamps_data = _load_voiceover_timestamps(timestamps_path)
    segment_count = len(_as_list_of_dicts(timestamps_data.get("segments")))

    bg_volume_db = _as_float(params.get("bg_volume_db"), default=-20.0)
    duck_ratio = _as_float(params.get("duck_ratio"), default=20.0)
    attack_ms = _as_float(params.get("attack_ms"), default=200.0)
    release_ms = _as_float(params.get("release_ms"), default=500.0)

    target_lufs = _as_float(params.get("target_loudness_lufs"), default=-14.0)
    target_tp = _as_float(params.get("target_tp"), default=-1.0)
    target_lra = _as_float(params.get("target_lra"), default=11.0)

    mixed_audio_path = output_dir / "mixed-audio.wav"
    report_path = output_dir / "audio-mix-report.json"
    raw_mixed_path = output_dir / "raw_mixed.wav"

    if resume and mixed_audio_path.exists() and report_path.exists():
        logger.info("Resume hit: reusing mixed-audio.wav and audio-mix-report.json")

    mix_start = time.perf_counter()
    mix_result: _MixResultData | None = None
    if not (resume and mixed_audio_path.exists() and report_path.exists()):
        try:
            mix_result = mix_audio(
                proxy_audio=proxy_path,
                voiceover_audio=voiceover_path,
                output_path=raw_mixed_path,
                bg_volume_db=bg_volume_db,
                duck_ratio=duck_ratio,
                attack_ms=attack_ms,
                release_ms=release_ms,
            )
        except MixError as exc:
            mix_exc = cast(_MixExc, cast(object, exc))
            raise AudioDesignFailure(
                code="AUDIO_MIX_FAILED",
                tier="retryable",
                message=f"FFmpeg mix failed (exit {mix_exc.return_code})",
                details={
                    "return_code": mix_exc.return_code,
                    "stderr": mix_exc.stderr,
                    "ffmpeg_cmd": mix_exc.ffmpeg_cmd,
                },
            ) from exc
    mix_time_sec = round(time.perf_counter() - mix_start, 3)

    loudnorm_start = time.perf_counter()
    loudnorm_result: _LoudnormResultData | None = None
    if not (resume and mixed_audio_path.exists() and report_path.exists()):
        try:
            loudnorm_result = normalize(
                input_path=raw_mixed_path,
                output_path=mixed_audio_path,
                target_lufs=target_lufs,
                target_tp=target_tp,
                target_lra=target_lra,
            )
        except LoudnormError as exc:
            loudnorm_exc = cast(_LoudnormExc, cast(object, exc))
            raise AudioDesignFailure(
                code="AUDIO_LOUDNORM_FAILED",
                tier="retryable",
                message=f"FFmpeg loudnorm failed (exit {loudnorm_exc.return_code})",
                details={
                    "return_code": loudnorm_exc.return_code,
                    "stderr": loudnorm_exc.stderr,
                    "ffmpeg_cmd": loudnorm_exc.ffmpeg_cmd,
                },
            ) from exc
    loudnorm_time_sec = round(time.perf_counter() - loudnorm_start, 3)

    try:
        loudness = measure_loudness(mixed_audio_path)
    except QcError as exc:
        qc_exc = cast(_QcExc, cast(object, exc))
        raise AudioDesignFailure(
            code="AUDIO_QC_FAILED",
            tier="unrecoverable",
            message="QC failed for mixed-audio.wav",
            details={"stderr": qc_exc.stderr},
        ) from exc

    pass1_measured: JsonDict = {}
    if loudnorm_result is not None:
        pass1_measured = loudnorm_result.pass1_data
    elif report_path.exists():
        old_report = _load_json_object(report_path)
        loudnorm_section = _as_dict(old_report.get("loudnorm"))
        pass1_measured = _as_dict(loudnorm_section.get("pass1_measured"))

    report = build_audio_mix_report(
        bg_volume_db=bg_volume_db,
        duck_ratio=duck_ratio,
        attack_ms=attack_ms,
        release_ms=release_ms,
        target_lufs=target_lufs,
        target_tp=target_tp,
        target_lra=target_lra,
        pass1_measured=pass1_measured,
        output=loudness,
    )
    _write_json(report_path, report)

    if raw_mixed_path.exists():
        raw_mixed_path.unlink()

    mixed_audio_sha = file_sha256(mixed_audio_path)
    report_sha = file_sha256(report_path)
    outputs: list[JsonDict] = [
        {"role": "mixed_audio", "path": "mixed-audio.wav", "sha256": mixed_audio_sha},
        {"role": "audio_mix_report", "path": "audio-mix-report.json", "sha256": report_sha},
    ]

    qc_data = _as_dict(report.get("qc"))
    qc_overall = _as_str(qc_data.get("overall"), default="fail")
    if qc_overall != "pass":
        failed_checks: list[str] = []
        if not bool(qc_data.get("lufs_in_range")):
            failed_checks.append("lufs_in_range")
        if not bool(qc_data.get("tp_below_limit")):
            failed_checks.append("tp_below_limit")
        raise AudioDesignFailure(
            code="AUDIO_QC_FAILED",
            tier="unrecoverable",
            message=f"QC checks failed: {','.join(failed_checks)}",
            details={
                "audio_mix_report": "audio-mix-report.json",
                "failed_checks": failed_checks,
            },
        )

    metrics: JsonDict = {
        "render_mode": "sidechaincompress",
        "input_proxy_duration_sec": proxy_probe.duration_sec,
        "input_voiceover_duration_sec": voiceover_probe.duration_sec,
        "output_duration_sec": loudness.duration_sec,
        "bg_volume_db": bg_volume_db,
        "measured_lufs": loudness.measured_lufs,
        "measured_tp_dbtp": loudness.measured_tp_dbtp,
        "measured_lra_lu": loudness.measured_lra_lu,
        "qc_overall": qc_overall,
        "mix_time_sec": mix_time_sec,
        "loudnorm_time_sec": loudnorm_time_sec,
        "voiceover_segments": segment_count,
    }
    if mix_result is not None:
        metrics["mix_ffmpeg_cmd"] = mix_result.ffmpeg_cmd
    if loudnorm_result is not None:
        metrics["loudnorm_ffmpeg_cmd"] = loudnorm_result.pass2_cmd

    provenance: JsonDict = {
        "tool_versions": {
            "ffmpeg": _ffmpeg_tool_version("ffmpeg"),
            "ffprobe": _ffmpeg_tool_version("ffprobe"),
        },
        "contracts_version": str(manifest.get("schema_version", "1.0")),
        "hostname": socket.gethostname(),
    }

    result: JsonDict = {
        "schema_version": "1.0",
        "ok": True,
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
    return result


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if _as_str(manifest.get("module_name"), default="") != MODULE_NAME:
        reason = f"module_name must be {MODULE_NAME}"
        raise AudioDesignFailure(
            code="AUDIO_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {reason}",
            details={"validation_error": reason},
        )
    _ = _find_input(manifest, role="proxy_audio")
    _ = _find_input(manifest, role="voiceover_audio")
    _ = _find_input(manifest, role="voiceover_timestamps")


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists() or not path.is_file():
        reason = f"manifest not found: {path}"
        raise AudioDesignFailure(
            code="AUDIO_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {reason}",
            details={"validation_error": reason},
        )
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        reason = "manifest must be a JSON object"
        raise AudioDesignFailure(
            code="AUDIO_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {reason}",
            details={"validation_error": reason},
        )
    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:
        reason = str(exc)
        raise AudioDesignFailure(
            code="AUDIO_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {reason}",
            details={"validation_error": reason},
        ) from exc
    return manifest


def _find_input(manifest: JsonDict, *, role: str) -> JsonDict:
    inputs_raw = manifest.get("inputs")
    if not isinstance(inputs_raw, list):
        reason = "inputs must be an array"
        raise AudioDesignFailure(
            code="AUDIO_INVALID_MANIFEST",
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
            raise AudioDesignFailure(
                code="AUDIO_INVALID_MANIFEST",
                tier="unrecoverable",
                message=f"Manifest validation failed: {reason}",
                details={"validation_error": reason},
            )
    reason = f"inputs must include role={role}"
    raise AudioDesignFailure(
        code="AUDIO_INVALID_MANIFEST",
        tier="unrecoverable",
        message=f"Manifest validation failed: {reason}",
        details={"validation_error": reason},
    )


def _resolve_input_path(*, run_dir: Path, value: str) -> Path:
    path = Path(value).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (run_dir / path).resolve()


def _ensure_input_exists(*, role: str, path: Path, display_path: str) -> None:
    if not path.exists() or not path.is_file():
        raise AudioDesignFailure(
            code="AUDIO_INPUT_NOT_FOUND",
            tier="unrecoverable",
            message=f"Input file not found: {display_path}",
            details={"role": role, "path": display_path},
        )


def _ensure_disk_space(*, output_dir: Path, proxy_audio_path: Path, voiceover_path: Path) -> None:
    usage = shutil.disk_usage(output_dir)
    required_bytes = (proxy_audio_path.stat().st_size + voiceover_path.stat().st_size) * 3
    if usage.free < required_bytes:
        required_mb = round(required_bytes / (1024 * 1024), 2)
        available_mb = round(usage.free / (1024 * 1024), 2)
        raise AudioDesignFailure(
            code="AUDIO_DISK_FULL",
            tier="retryable",
            message="Insufficient disk space",
            details={"required_mb": required_mb, "available_mb": available_mb},
        )


def _probe_audio(path: Path) -> _AudioProbeData:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise AudioDesignFailure(
            code="AUDIO_INPUT_CORRUPT",
            tier="unrecoverable",
            message=f"Input file corrupt or unreadable: {path}",
            details={"stderr": completed.stderr.strip()},
        )
    try:
        payload = cast(object, json.loads(completed.stdout))
    except json.JSONDecodeError as exc:
        raise AudioDesignFailure(
            code="AUDIO_INPUT_CORRUPT",
            tier="unrecoverable",
            message=f"Input file corrupt or unreadable: {path}",
            details={"stderr": str(exc)},
        ) from exc
    if not isinstance(payload, dict):
        raise AudioDesignFailure(
            code="AUDIO_INPUT_CORRUPT",
            tier="unrecoverable",
            message=f"Input file corrupt or unreadable: {path}",
            details={"stderr": "ffprobe output must be object"},
        )
    data = cast(JsonDict, payload)
    streams = _as_list_of_dicts(data.get("streams"))
    audio_stream = {}
    for item in streams:
        if item.get("codec_type") == "audio":
            audio_stream = item
            break
    if not audio_stream:
        raise AudioDesignFailure(
            code="AUDIO_INPUT_CORRUPT",
            tier="unrecoverable",
            message=f"Input file corrupt or unreadable: {path}",
            details={"stderr": "no audio stream"},
        )
    format_data = _as_dict(data.get("format"))
    duration_sec = _as_float(format_data.get("duration"), default=0.0)
    if duration_sec <= 0:
        duration_sec = _as_float(audio_stream.get("duration"), default=0.0)
    sample_rate = _as_optional_int(audio_stream.get("sample_rate"))
    channels = _as_optional_int(audio_stream.get("channels"))
    codec_name_raw = audio_stream.get("codec_name")
    codec_name = codec_name_raw if isinstance(codec_name_raw, str) else None
    return _AudioProbe(
        duration_sec=duration_sec,
        sample_rate=sample_rate,
        channels=channels,
        codec_name=codec_name,
    )


def _load_voiceover_timestamps(path: Path) -> JsonDict:
    payload = _load_json_object(path)
    segments = payload.get("segments")
    if not isinstance(segments, list):
        raise AudioDesignFailure(
            code="AUDIO_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest validation failed: voiceover_timestamps.segments must be array",
            details={"validation_error": "voiceover_timestamps.segments must be array"},
        )
    return payload


def _load_json_object(path: Path) -> JsonDict:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = cast(object, json.load(f))
    except Exception as exc:
        raise AudioDesignFailure(
            code="AUDIO_INPUT_CORRUPT",
            tier="unrecoverable",
            message=f"Input file corrupt or unreadable: {path}",
            details={"error": str(exc)},
        ) from exc
    if not isinstance(data, dict):
        raise AudioDesignFailure(
            code="AUDIO_INPUT_CORRUPT",
            tier="unrecoverable",
            message=f"Input file corrupt or unreadable: {path}",
            details={"error": "JSON payload must be object"},
        )
    return cast(JsonDict, data)


def _clean_outputs(output_dir: Path) -> None:
    for file_name in ("mixed-audio.wav", "audio-mix-report.json", "raw_mixed.wav", "result.json"):
        target = output_dir / file_name
        if target.exists():
            target.unlink()


def _manifest_inputs_hash(manifest: JsonDict) -> str:
    digest = hashlib.sha256(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    return f"sha256:{digest}"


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
    mixed_path = output_dir / "mixed-audio.wav"
    if mixed_path.exists() and mixed_path.is_file():
        outputs.append(
            {"role": "mixed_audio", "path": "mixed-audio.wav", "sha256": file_sha256(mixed_path)}
        )
    report_path = output_dir / "audio-mix-report.json"
    if report_path.exists() and report_path.is_file():
        outputs.append(
            {
                "role": "audio_mix_report",
                "path": "audio-mix-report.json",
                "sha256": file_sha256(report_path),
            }
        )
    return outputs


def _tier_to_exit_code(tier: str) -> int:
    return EXIT_RETRYABLE if tier == "retryable" else EXIT_UNRECOVERABLE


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


def _as_optional_int(value: object) -> int | None:
    parsed = _as_int(value, default=0)
    if parsed == 0 and value not in {0, "0", 0.0}:
        return None
    return parsed


def _as_list_of_dicts(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    result: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


def _ensure_ffmpeg_available() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        try:
            completed = subprocess.run(
                [tool, "-version"],
                check=False,
                capture_output=True,
                text=True,
            )
        except FileNotFoundError as exc:
            raise AudioDesignFailure(
                code="AUDIO_UNEXPECTED",
                tier="unrecoverable",
                message="FFmpeg not found in PATH",
                details={"tool": tool},
            ) from exc
        if completed.returncode != 0:
            raise AudioDesignFailure(
                code="AUDIO_UNEXPECTED",
                tier="unrecoverable",
                message="FFmpeg not found in PATH",
                details={"tool": tool},
            )


def _ffmpeg_tool_version(tool: str) -> str:
    completed = subprocess.run([tool, "-version"], check=False, capture_output=True, text=True)
    first_line = completed.stdout.splitlines()[0] if completed.stdout else ""
    return first_line.strip() or "unknown"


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
