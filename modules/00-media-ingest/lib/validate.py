from __future__ import annotations

import json
import shutil
from pathlib import Path

from .probe import ProbeError, is_probe_readable

JsonDict = dict[str, object]


class ValidationError(RuntimeError):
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


def ensure_disk_space(output_dir: Path, source_size_bytes: int, multiplier: int = 3) -> None:
    try:
        usage = shutil.disk_usage(output_dir)
    except OSError as exc:
        raise ValidationError(
            code="INGEST_DISK_CHECK_FAILED",
            tier="retryable",
            message=f"Cannot check disk space: {exc}",
            details={
                "output_dir": str(output_dir),
                "os_error": str(exc),
                "errno": getattr(exc, "errno", None),
            },
        ) from exc
    required = source_size_bytes * multiplier
    if usage.free < required:
        raise ValidationError(
            code="INGEST_DISK_FULL",
            tier="retryable",
            message="Insufficient disk space for ingest output",
            details={"required_bytes": required, "available_bytes": usage.free},
        )


def ensure_source_duration(duration_sec: float, max_duration_min: int) -> None:
    max_duration_sec = float(max_duration_min * 60)
    if duration_sec > max_duration_sec:
        raise ValidationError(
            code="INGEST_DURATION_EXCEEDED",
            tier="unrecoverable",
            message="Source duration exceeds configured limit",
            details={"duration_sec": duration_sec, "max_duration_sec": max_duration_sec},
        )


def is_low_resolution(height: int) -> bool:
    return height < 480


def ensure_probe_is_healthy(raw_probe: JsonDict) -> None:
    error_payload = raw_probe.get("error")
    if isinstance(error_payload, dict):
        raise ValidationError(
            code="INGEST_FILE_CORRUPT",
            tier="unrecoverable",
            message="FFprobe reported source corruption",
            details={"ffprobe_error": error_payload},
        )

    serialized = json.dumps(raw_probe, ensure_ascii=False).lower()
    if "corrupt" in serialized or "error" in serialized:
        raise ValidationError(
            code="INGEST_FILE_CORRUPT",
            tier="unrecoverable",
            message="Source media appears corrupted based on FFprobe output",
        )


def ensure_duration_drift(source_duration_sec: float, proxy_duration_sec: float) -> float:
    drift = abs(proxy_duration_sec - source_duration_sec)
    if drift > 0.5:
        raise ValidationError(
            code="INGEST_DURATION_DRIFT",
            tier="retryable",
            message="Proxy duration drift exceeds 0.5 seconds",
            details={
                "source_duration_sec": source_duration_sec,
                "proxy_duration_sec": proxy_duration_sec,
                "duration_drift_sec": drift,
            },
        )
    return drift


def artifact_is_resumable(path: Path, *, must_probe: bool) -> bool:
    if not path.exists() or not path.is_file():
        return False
    if not must_probe:
        return True
    try:
        return is_probe_readable(path)
    except ProbeError:
        return False
