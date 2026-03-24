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


class _VideoInfo(Protocol):
    codec: str | None
    width: int
    height: int
    vfr_source: bool
    hdr: bool


class _AudioTrack(Protocol):
    sample_rate: int | None
    channels: int


class _SourceProbe(Protocol):
    duration_sec: float
    video: _VideoInfo
    audio_tracks: list[_AudioTrack]


class _ValidationExc(Protocol):
    code: str
    tier: str
    message: str
    details: JsonDict


class _TranscodeExc(Protocol):
    return_code: int
    stderr: str


class _TranscodeProxyCallable(Protocol):
    def __call__(
        self,
        input_path: Path,
        output_path: Path,
        *,
        proxy_height: int,
        target_fps: int,
        allow_hwaccel: bool,
    ) -> tuple[bool, str]: ...


class _ArtifactResumableCallable(Protocol):
    def __call__(self, path: Path, *, must_probe: bool) -> bool: ...


_metadata_module = importlib.import_module("lib.metadata")
_probe_module = importlib.import_module("lib.probe")
_transcode_module = importlib.import_module("lib.transcode")
_validate_module = importlib.import_module("lib.validate")

build_metadata = cast(Callable[..., JsonDict], getattr(_metadata_module, "build_metadata"))
ProbeError = cast(type[Exception], getattr(_probe_module, "ProbeError"))
parse_probe = cast(Callable[[JsonDict], _SourceProbe], getattr(_probe_module, "parse_probe"))
probe_media = cast(Callable[[Path], JsonDict], getattr(_probe_module, "probe_media"))
select_audio_track = cast(
    Callable[[list[_AudioTrack]], tuple[int | None, str, bool]],
    getattr(_probe_module, "select_audio_track"),
)
TranscodeError = cast(type[Exception], getattr(_transcode_module, "TranscodeError"))
extract_audio = cast(Callable[[Path, Path, int], str], getattr(_transcode_module, "extract_audio"))
get_tool_versions = cast(Callable[[], JsonDict], getattr(_transcode_module, "get_tool_versions"))
transcode_proxy = cast(
    _TranscodeProxyCallable,
    getattr(_transcode_module, "transcode_proxy"),
)
ValidationError = cast(type[Exception], getattr(_validate_module, "ValidationError"))
artifact_is_resumable = cast(
    _ArtifactResumableCallable,
    getattr(_validate_module, "artifact_is_resumable"),
)
ensure_disk_space = cast(
    Callable[[Path, int], None], getattr(_validate_module, "ensure_disk_space")
)
ensure_duration_drift = cast(
    Callable[[float, float], float],
    getattr(_validate_module, "ensure_duration_drift"),
)
ensure_probe_is_healthy = cast(
    Callable[[JsonDict], None],
    getattr(_validate_module, "ensure_probe_is_healthy"),
)
ensure_source_duration = cast(
    Callable[[float, int], None],
    getattr(_validate_module, "ensure_source_duration"),
)
is_low_resolution = cast(Callable[[int], bool], getattr(_validate_module, "is_low_resolution"))

MODULE_NAME = "00-media-ingest"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_UNRECOVERABLE = 30


class IngestFailure(RuntimeError):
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
    parser = argparse.ArgumentParser(prog="00-media-ingest")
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
    except IngestFailure as exc:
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
            code="INGEST_UNEXPECTED",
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

    attempt = _as_int(manifest.get("attempt"), default=1)
    params = _as_dict(manifest.get("params"))
    inputs = _as_inputs(manifest.get("inputs"))

    source_input = _find_source_input(inputs)
    source_path = Path(cast(str, source_input["path"])).expanduser().resolve()
    if not source_path.exists() or not source_path.is_file():
        raise IngestFailure(
            code="INGEST_FILE_NOT_FOUND",
            tier="unrecoverable",
            message=f"Source file not found: {source_path}",
        )

    expected_sha = source_input.get("sha256")
    source_sha = file_sha256(source_path)
    if isinstance(expected_sha, str) and expected_sha and expected_sha != source_sha:
        raise IngestFailure(
            code="INGEST_HASH_MISMATCH",
            tier="unrecoverable",
            message="Source sha256 does not match manifest",
            details={"expected": expected_sha, "actual": source_sha},
        )

    proxy_height = _as_int(params.get("proxy_height"), default=720)
    target_fps = _as_int(params.get("target_fps"), default=25)
    max_duration_min = _as_int(params.get("max_duration_min"), default=40)
    no_hwaccel = bool(params.get("no_hwaccel", False))

    try:
        source_size = source_path.stat().st_size
    except OSError as exc:
        raise IngestFailure(
            code="INGEST_SOURCE_INACCESSIBLE",
            tier="retryable",
            message=f"Cannot stat source file: {exc}",
            details={
                "source_path": str(source_path),
                "errno": getattr(exc, "errno", None),
            },
        ) from exc
    try:
        ensure_disk_space(output_dir, source_size)
    except ValidationError as exc:
        raise _from_validation(cast(_ValidationExc, cast(object, exc))) from exc

    try:
        source_raw_probe = probe_media(source_path)
    except ProbeError as exc:
        raise IngestFailure(
            code="INGEST_FILE_CORRUPT",
            tier="unrecoverable",
            message=str(exc),
        ) from exc
    try:
        ensure_probe_is_healthy(source_raw_probe)
    except ValidationError as exc:
        raise _from_validation(cast(_ValidationExc, cast(object, exc))) from exc
    source_probe = parse_probe(source_raw_probe)
    try:
        ensure_source_duration(source_probe.duration_sec, max_duration_min)
    except ValidationError as exc:
        raise _from_validation(cast(_ValidationExc, cast(object, exc))) from exc

    low_res = is_low_resolution(source_probe.video.height)
    selected_track, selection_reason, all_commentary = select_audio_track(source_probe.audio_tracks)
    audio_available = selected_track is not None
    if all_commentary:
        logger.warning("All audio tracks are commentary; selected lowest index track")

    proxy_path = output_dir / "proxy.mp4"
    audio_path = output_dir / "audio.wav"
    metadata_path = output_dir / "metadata.json"

    proxy_ready = resume and artifact_is_resumable(proxy_path, must_probe=True)
    hwaccel_used = False
    transcode_time_sec = 0.0
    ffmpeg_log = ""
    if proxy_ready:
        logger.info("Resume hit: reusing proxy.mp4")
    else:
        transcode_start = time.perf_counter()
        try:
            hwaccel_used, ffmpeg_log = transcode_proxy(
                source_path,
                proxy_path,
                proxy_height=proxy_height,
                target_fps=target_fps,
                allow_hwaccel=not no_hwaccel,
            )
        except TranscodeError as exc:
            transcode_error = cast(_TranscodeExc, cast(object, exc))
            raise IngestFailure(
                code="INGEST_TRANSCODE_FAILED",
                tier="retryable",
                message=str(exc),
                details={
                    "return_code": transcode_error.return_code,
                    "stderr": transcode_error.stderr,
                },
            ) from exc
        transcode_time_sec = time.perf_counter() - transcode_start
        logger.info("Proxy transcode completed")

    try:
        proxy_raw_probe = probe_media(proxy_path)
    except ProbeError as exc:
        raise IngestFailure(
            code="INGEST_TRANSCODE_FAILED",
            tier="retryable",
            message=f"Proxy file is not probe readable: {exc}",
        ) from exc
    proxy_probe = parse_probe(proxy_raw_probe)

    try:
        drift = ensure_duration_drift(source_probe.duration_sec, proxy_probe.duration_sec)
    except ValidationError as exc:
        validation_error = cast(_ValidationExc, cast(object, exc))
        if not no_hwaccel and hwaccel_used:
            logger.warning("Duration drift too high after hw transcode, retrying with software")
            try:
                _, ffmpeg_log = transcode_proxy(
                    source_path,
                    proxy_path,
                    proxy_height=proxy_height,
                    target_fps=target_fps,
                    allow_hwaccel=False,
                )
                proxy_probe = parse_probe(probe_media(proxy_path))
                drift = ensure_duration_drift(source_probe.duration_sec, proxy_probe.duration_sec)
                hwaccel_used = False
            except (TranscodeError, ProbeError, ValidationError) as retry_exc:
                details: JsonDict = {"initial_drift": cast(object, validation_error.details)}
                if isinstance(retry_exc, ValidationError):
                    details["retry_drift"] = cast(
                        object,
                        cast(_ValidationExc, cast(object, retry_exc)).details,
                    )
                elif isinstance(retry_exc, TranscodeError):
                    details["retry_stderr"] = cast(
                        _TranscodeExc,
                        cast(object, retry_exc),
                    ).stderr
                raise IngestFailure(
                    code="INGEST_DURATION_DRIFT",
                    tier="retryable",
                    message="Duration drift remains above threshold after software retry",
                    details=details,
                ) from retry_exc
        else:
            raise _from_validation(validation_error) from exc

    audio_info: JsonDict | None = None
    if selected_track is not None:
        audio_ready = resume and artifact_is_resumable(audio_path, must_probe=True)
        if audio_ready:
            logger.info("Resume hit: reusing audio.wav")
        else:
            try:
                _ = extract_audio(source_path, audio_path, selected_track)
            except TranscodeError as exc:
                transcode_error = cast(_TranscodeExc, cast(object, exc))
                raise IngestFailure(
                    code="INGEST_TRANSCODE_FAILED",
                    tier="retryable",
                    message=str(exc),
                    details={
                        "return_code": transcode_error.return_code,
                        "stderr": transcode_error.stderr,
                    },
                ) from exc

        audio_raw = probe_media(audio_path)
        audio_format = audio_raw.get("format")
        audio_duration = 0.0
        audio_sr: int | None = None
        audio_ch = 1
        if isinstance(audio_format, dict):
            dur_val = audio_format.get("duration")
            if isinstance(dur_val, (int, float, str)):
                try:
                    audio_duration = float(dur_val)
                except (ValueError, TypeError):
                    pass
        audio_streams_raw = audio_raw.get("streams")
        if isinstance(audio_streams_raw, list):
            for astream in audio_streams_raw:
                if isinstance(astream, dict) and astream.get("codec_type") == "audio":
                    ch_val = astream.get("channels")
                    if isinstance(ch_val, int):
                        audio_ch = ch_val
                    sr_val = astream.get("sample_rate")
                    if isinstance(sr_val, (int, str)):
                        try:
                            audio_sr = int(sr_val)
                        except (ValueError, TypeError):
                            pass
                    break
        audio_info = {
            "path": "audio.wav",
            "sha256": file_sha256(audio_path),
            "duration_sec": audio_duration,
            "sample_rate": audio_sr if audio_sr is not None else 44100,
            "channels": audio_ch,
            "bit_depth": 16,
        }

    quality_flags: JsonDict = {
        "low_res": low_res,
        "vfr_source": source_probe.video.vfr_source,
        "audio_available": audio_available,
        "hdr_source": source_probe.video.hdr,
    }

    proxy_info: JsonDict = {
        "path": "proxy.mp4",
        "sha256": file_sha256(proxy_path),
        "width": proxy_probe.video.width,
        "height": proxy_probe.video.height,
        "fps": target_fps,
        "fps_mode": "cfr",
        "duration_sec": proxy_probe.duration_sec,
        "duration_drift_sec": drift,
        "codec": proxy_probe.video.codec,
        "pix_fmt": "yuv420p",
        "hwaccel_used": hwaccel_used,
    }

    rights: JsonDict = {
        "source_type": params["source_type"],
        "right_basis": params["right_basis"],
        "source_url": params.get("source_url"),
        "license_note": params.get("license_note"),
        "risk_hint": params.get("risk_hint"),
    }

    metadata = build_metadata(
        source_path=source_path,
        source_sha256=source_sha,
        source_probe=source_probe,
        selected_audio_track=selected_track,
        selection_reason=selection_reason,
        proxy_info=proxy_info,
        audio_info=audio_info,
        rights=rights,
        quality_flags=quality_flags,
    )
    _write_json(metadata_path, metadata)

    outputs: list[JsonDict] = [
        {"role": "proxy_video", "path": "proxy.mp4", "sha256": proxy_info["sha256"]},
        {"role": "media_metadata", "path": "metadata.json", "sha256": file_sha256(metadata_path)},
    ]
    if audio_info is not None:
        outputs.append(
            {
                "role": "source_audio",
                "path": "audio.wav",
                "sha256": audio_info["sha256"],
            }
        )

    tool_versions = get_tool_versions()
    provenance: JsonDict = {
        "tool_versions": {
            "ffmpeg": cast(str, tool_versions.get("ffmpeg", "unknown")),
            "ffprobe": cast(str, tool_versions.get("ffprobe", "unknown")),
        },
        "contracts_version": str(manifest.get("schema_version", "1.0")),
        "hostname": cast(str, tool_versions.get("hostname", "unknown")),
    }

    metrics: JsonDict = {
        "source_duration_sec": source_probe.duration_sec,
        "proxy_duration_sec": proxy_probe.duration_sec,
        "duration_drift_sec": drift,
        "source_resolution": f"{source_probe.video.width}x{source_probe.video.height}",
        "proxy_resolution": f"{proxy_probe.video.width}x{proxy_probe.video.height}",
        "transcode_time_sec": round(transcode_time_sec, 3),
        "hwaccel_used": hwaccel_used,
        "audio_track_count": len(source_probe.audio_tracks),
        "selected_audio_track": selected_track,
        "vfr_detected": source_probe.video.vfr_source,
    }
    if ffmpeg_log:
        metrics["ffmpeg_log_excerpt"] = ffmpeg_log[-500:]

    result: JsonDict = {
        "schema_version": "1.0",
        "ok": True,
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": str(manifest.get("run_id", "")),
        "attempt": attempt,
        "inputs_hash": _manifest_inputs_hash(manifest),
        "outputs": outputs,
        "metrics": metrics,
        "provenance": provenance,
        "error": None,
    }
    return result


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if str(manifest.get("module_name", "")) != MODULE_NAME:
        raise IngestFailure(
            code="INGEST_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest module_name must be {MODULE_NAME}",
        )
    params = _as_dict(manifest.get("params"))
    if "source_type" not in params or "right_basis" not in params:
        raise IngestFailure(
            code="INGEST_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest params must include source_type and right_basis",
        )


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists() or not path.is_file():
        raise IngestFailure(
            code="INGEST_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Input manifest not found: {path}",
        )
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise IngestFailure(
            code="INGEST_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input manifest must be a JSON object",
        )
    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:
        raise IngestFailure(
            code="INGEST_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Input manifest schema validation failed: {exc}",
        ) from exc
    return manifest


def _find_source_input(inputs: list[JsonDict]) -> JsonDict:
    for item in inputs:
        if item.get("role") == "source_video":
            path = item.get("path")
            if isinstance(path, str) and path:
                return item
            break
    raise IngestFailure(
        code="INGEST_INVALID_MANIFEST",
        tier="unrecoverable",
        message="inputs must include role=source_video with non-empty path",
    )


def _as_inputs(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        raise IngestFailure(
            code="INGEST_INVALID_MANIFEST",
            tier="unrecoverable",
            message="inputs must be an array",
        )
    result: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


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


def _clean_outputs(output_dir: Path) -> None:
    for file_name in ("proxy.mp4", "audio.wav", "metadata.json", "result.json"):
        target = output_dir / file_name
        if target.exists():
            target.unlink()
    for orphan in output_dir.iterdir():
        if orphan.is_dir():
            shutil.rmtree(orphan)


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
        "outputs": [],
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


def _from_validation(exc: _ValidationExc) -> IngestFailure:
    return IngestFailure(code=exc.code, tier=exc.tier, message=exc.message, details=exc.details)


def _tier_to_exit_code(tier: str) -> int:
    return EXIT_RETRYABLE if tier == "retryable" else EXIT_UNRECOVERABLE


def _write_json(path: Path, payload: JsonDict) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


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
