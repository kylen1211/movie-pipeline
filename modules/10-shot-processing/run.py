from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
import shutil
import subprocess
import time
from pathlib import Path
from typing import cast

from movie_pipeline.core.events import append_event
from movie_pipeline.core.hashing import file_sha256
from movie_pipeline.core.log import get_logger
from movie_pipeline.core.paths import PROJECT_ROOT, get_artifacts_dir, get_run_dir
from movie_pipeline.core.result import write_result
from movie_pipeline.core.schema import validate_manifest

JsonDict = dict[str, object]

MODULE_NAME = "10-shot-processing"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_DEGRADED = 20
EXIT_UNRECOVERABLE = 30


class ShotProcessingFailure(RuntimeError):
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
    run_dir.mkdir(parents=True, exist_ok=True)

    manifest: JsonDict = {}
    try:
        manifest = _load_manifest(Path(input_manifest))
        if force:
            shots_dir = output_dir / "shots"
            if shots_dir.exists():
                shutil.rmtree(shots_dir)
        result = _execute(
            manifest=manifest,
            output_dir=output_dir,
            run_id=run_id,
            resume=resume,
            logger=logger,
        )
        processing_time = time.perf_counter() - start_ts
        result["processing_time_sec"] = round(processing_time, 3)
        _ = write_result(output_dir, result)
        logger.info("%s completed", MODULE_NAME)
        return EXIT_SUCCESS
    except ShotProcessingFailure as exc:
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
            code="SHOT_PROC_UNEXPECTED",
            tier="unrecoverable",
            message=f"Unexpected error: {exc}",
            details={"error_type": type(exc).__name__},
        )
        _ = write_result(output_dir, failure_result)
        return EXIT_UNRECOVERABLE


def _execute(
    *,
    manifest: JsonDict,
    output_dir: Path,
    run_id: str,
    resume: bool,
    logger: logging.Logger,
) -> JsonDict:
    _validate_manifest_contract(manifest)
    _ensure_ffmpeg_available()

    params = _as_dict(manifest.get("params"))
    inputs = _as_inputs(manifest.get("inputs"))

    target_width = _as_int(params.get("target_width"), default=1280)
    target_height = _as_int(params.get("target_height"), default=720)
    black_frame_threshold = _as_float(params.get("black_frame_threshold_sec"), default=0.5)

    shot_plan_input = _find_input_by_role(inputs, "shot_plan")
    proxy_input = _find_input_by_role(inputs, "proxy_video")

    if shot_plan_input is None:
        raise ShotProcessingFailure(
            code="SHOT_PROC_MISSING_INPUT",
            tier="unrecoverable",
            message="shot_plan input is required",
        )
    if proxy_input is None:
        raise ShotProcessingFailure(
            code="SHOT_PROC_MISSING_INPUT",
            tier="unrecoverable",
            message="proxy_video input is required",
        )

    shot_plan_path = _resolve_path(str(shot_plan_input.get("path", "")))
    proxy_path = _resolve_path(str(proxy_input.get("path", "")))

    if not shot_plan_path.is_file():
        raise ShotProcessingFailure(
            code="SHOT_PROC_MISSING_INPUT",
            tier="unrecoverable",
            message=f"shot-plan.json not found: {shot_plan_path}",
        )
    if not proxy_path.is_file():
        raise ShotProcessingFailure(
            code="SHOT_PROC_MISSING_INPUT",
            tier="unrecoverable",
            message=f"proxy video not found: {proxy_path}",
        )

    compliance_input = _find_input_by_role(inputs, "compliance_rules")
    compliance_applied = False
    if compliance_input is not None:
        logger.info("Compliance rules provided but not consumed in v1")

    shot_plan = _load_json(shot_plan_path)
    assignments = shot_plan.get("assignments")
    if not isinstance(assignments, list):
        raise ShotProcessingFailure(
            code="SHOT_PROC_INVALID_PLAN",
            tier="unrecoverable",
            message="shot-plan.json has no 'assignments' array",
        )

    cutter_mod = importlib.import_module("lib.cutter")
    cut_shot = getattr(cutter_mod, "cut_shot")
    probe_resolution = getattr(cutter_mod, "probe_resolution")
    detect_black_frames = getattr(cutter_mod, "detect_black_frames")

    style_mod = importlib.import_module("lib.style")
    load_style_config = getattr(style_mod, "load_style_config")
    style_fingerprint = getattr(style_mod, "style_fingerprint")

    validator_mod = importlib.import_module("lib.validator")
    validate_processed_shots = getattr(validator_mod, "validate_processed_shots")

    style_config_path = params.get("style_config_path")
    style_path = Path(str(style_config_path)) if style_config_path else None
    style = load_style_config(style_path)
    style_fp = style_fingerprint(style)

    shots_dir = output_dir / "shots"
    shots_dir.mkdir(parents=True, exist_ok=True)

    shot_reports: list[JsonDict] = []
    shot_index_entries: list[JsonDict] = []
    total_processed = 0

    for assignment in cast(list[JsonDict], assignments):
        segment_id = str(assignment.get("segment_id", ""))
        shots = assignment.get("shots")
        if not isinstance(shots, list):
            continue

        for shot_data in cast(list[JsonDict], shots):
            shot_id = str(shot_data.get("shot_id", ""))
            in_point = _as_float(shot_data.get("in_point"))
            out_point = _as_float(shot_data.get("out_point"))

            if not shot_id or out_point <= in_point:
                shot_reports.append(
                    {
                        "shot_id": shot_id,
                        "segment_id": segment_id,
                        "status": "skipped",
                        "reason": "invalid time range",
                    }
                )
                continue

            output_path = shots_dir / f"{shot_id}.mp4"

            if resume and output_path.is_file():
                w, h = probe_resolution(output_path)
                if w == target_width and h == target_height:
                    shot_reports.append(
                        {
                            "shot_id": shot_id,
                            "segment_id": segment_id,
                            "status": "ok",
                            "resumed": True,
                            "resolution_mismatch": False,
                            "black_frame_warning": False,
                        }
                    )
                    shot_index_entries.append(
                        {
                            "shot_id": shot_id,
                            "segment_id": segment_id,
                            "path": f"shots/{shot_id}.mp4",
                            "in_point": round(in_point, 3),
                            "out_point": round(out_point, 3),
                            "duration_sec": round(out_point - in_point, 3),
                        }
                    )
                    total_processed += 1
                    continue

            ok = cut_shot(
                proxy_path=proxy_path,
                output_path=output_path,
                in_point=in_point,
                out_point=out_point,
                target_width=target_width,
                target_height=target_height,
                logger=logger,
            )

            if not ok:
                shot_reports.append(
                    {
                        "shot_id": shot_id,
                        "segment_id": segment_id,
                        "status": "failed",
                        "reason": "ffmpeg cut failed",
                        "resolution_mismatch": False,
                        "black_frame_warning": False,
                    }
                )
                continue

            w, h = probe_resolution(output_path)
            res_mismatch = w != target_width or h != target_height

            black_sec = detect_black_frames(output_path, threshold=black_frame_threshold)
            shot_duration = out_point - in_point
            black_warning = black_sec > black_frame_threshold and black_sec > shot_duration * 0.5

            shot_reports.append(
                {
                    "shot_id": shot_id,
                    "segment_id": segment_id,
                    "status": "ok",
                    "resumed": False,
                    "resolution_mismatch": res_mismatch,
                    "black_frame_warning": black_warning,
                    "output_width": w,
                    "output_height": h,
                    "black_frame_sec": round(black_sec, 3),
                }
            )
            shot_index_entries.append(
                {
                    "shot_id": shot_id,
                    "segment_id": segment_id,
                    "path": f"shots/{shot_id}.mp4",
                    "in_point": round(in_point, 3),
                    "out_point": round(out_point, 3),
                    "duration_sec": round(out_point - in_point, 3),
                }
            )
            total_processed += 1

    validation_metrics = validate_processed_shots(
        reports=shot_reports,
        target_width=target_width,
        target_height=target_height,
        logger=logger,
    )

    shots_index: JsonDict = {
        "schema_version": "1.0",
        "total_shots": len(shot_index_entries),
        "target_resolution": f"{target_width}x{target_height}",
        "style_fingerprint": style_fp,
        "compliance_applied": compliance_applied,
        "shots": shot_index_entries,
    }
    shots_index_path = output_dir / "processed-shots-index.json"
    _write_json(shots_index_path, shots_index)

    shot_report: JsonDict = {
        "schema_version": "1.0",
        "total_shots": len(shot_reports),
        "style_fingerprint": style_fp,
        "compliance_applied": compliance_applied,
        "validation": validation_metrics,
        "shots": shot_reports,
    }
    report_path = output_dir / "shot-report.json"
    _write_json(report_path, shot_report)

    failed_count = int(validation_metrics.get("failed", 0))
    total_count = int(validation_metrics.get("total_shots", 0))
    is_degraded = failed_count > 0 and total_processed > 0
    is_failed = total_processed == 0 and total_count > 0

    if is_failed:
        raise ShotProcessingFailure(
            code="SHOT_PROC_ALL_FAILED",
            tier="unrecoverable",
            message=f"All {total_count} shots failed processing",
            details=validation_metrics,
        )

    outputs = [
        {
            "role": "processed_shots_index",
            "path": "processed-shots-index.json",
            "sha256": file_sha256(shots_index_path),
        },
        {"role": "shot_report", "path": "shot-report.json", "sha256": file_sha256(report_path)},
    ]

    metrics: JsonDict = {
        "total_shots": total_count,
        "processed": total_processed,
        "failed": failed_count,
        "skipped": int(validation_metrics.get("skipped", 0)),
        "success_rate_pct": validation_metrics.get("success_rate_pct", 0.0),
        "black_frame_warnings": int(validation_metrics.get("black_frame_warnings", 0)),
        "resolution_mismatches": int(validation_metrics.get("resolution_mismatches", 0)),
        "target_resolution": f"{target_width}x{target_height}",
        "style_fingerprint": style_fp,
        "compliance_applied": compliance_applied,
        "degraded": is_degraded,
    }

    attempt = _as_int(manifest.get("attempt"), default=1)
    inputs_hash = _manifest_inputs_hash(manifest)
    return {
        "schema_version": "1.0",
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": run_id,
        "attempt": attempt,
        "inputs_hash": inputs_hash,
        "ok": not is_degraded,
        "outputs": outputs,
        "metrics": metrics,
        "error": None,
    }


def _load_manifest(path: Path) -> JsonDict:
    if not path.is_file():
        raise ShotProcessingFailure(
            code="SHOT_PROC_MISSING_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest not found: {path}",
        )
    with open(path) as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ShotProcessingFailure(
            code="SHOT_PROC_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest must be a JSON object",
        )
    return cast(JsonDict, data)


def _validate_manifest_contract(manifest: JsonDict) -> None:
    schema_version = manifest.get("schema_version")
    module_name = manifest.get("module_name")
    if module_name is not None and str(module_name) != MODULE_NAME:
        raise ShotProcessingFailure(
            code="SHOT_PROC_WRONG_MODULE",
            tier="unrecoverable",
            message=f"Manifest module_name '{module_name}' != '{MODULE_NAME}'",
        )


def _ensure_ffmpeg_available() -> None:
    for cmd in ("ffmpeg", "ffprobe"):
        if shutil.which(cmd) is None:
            raise ShotProcessingFailure(
                code="SHOT_PROC_MISSING_DEP",
                tier="unrecoverable",
                message=f"{cmd} not found in PATH",
            )


def _find_input_by_role(inputs: list[JsonDict], role: str) -> JsonDict | None:
    for inp in inputs:
        if str(inp.get("role", "")) == role:
            return inp
    return None


def _resolve_path(path_str: str) -> Path:
    return Path(path_str).expanduser().resolve()


def _load_json(path: Path) -> JsonDict:
    with open(path) as f:
        data = json.load(f)
    return cast(JsonDict, data) if isinstance(data, dict) else {}


def _write_json(path: Path, data: JsonDict) -> None:
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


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
    return {
        "schema_version": "1.0",
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": run_id,
        "attempt": attempt,
        "inputs_hash": _manifest_inputs_hash(manifest),
        "ok": False,
        "outputs": [],
        "metrics": {},
        "processing_time_sec": round(processing_time, 3),
        "error": {
            "code": code,
            "tier": tier,
            "message": message,
            "details": details,
        },
    }


def _tier_to_exit_code(tier: str) -> int:
    if tier == "degradable":
        return EXIT_DEGRADED
    return EXIT_UNRECOVERABLE


def _as_dict(value: object) -> JsonDict:
    return cast(JsonDict, value) if isinstance(value, dict) else {}


def _as_inputs(value: object) -> list[JsonDict]:
    if isinstance(value, list):
        return [cast(JsonDict, v) for v in value if isinstance(v, dict)]
    return []


def _as_int(value: object, *, default: int = 0) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


def _as_float(value: object, *, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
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
