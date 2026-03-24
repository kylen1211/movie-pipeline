from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
import shutil
import socket
import time
from pathlib import Path
from typing import Callable, cast

from movie_pipeline.core.events import append_event
from movie_pipeline.core.hashing import file_sha256
from movie_pipeline.core.log import get_logger
from movie_pipeline.core.paths import PROJECT_ROOT, get_artifacts_dir, get_run_dir
from movie_pipeline.core.result import write_result
from movie_pipeline.core.schema import validate_manifest

JsonDict = dict[str, object]

_planner = importlib.import_module("lib.planner")
_validator = importlib.import_module("lib.validator")

create_shot_plan = cast(
    Callable[..., JsonDict],
    getattr(_planner, "create_shot_plan"),
)
validate_plan = cast(
    Callable[[JsonDict, float], tuple[JsonDict, bool]],
    getattr(_validator, "validate_plan"),
)

MODULE_NAME = "09-shot-planning"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_DEGRADED = 20
EXIT_UNRECOVERABLE = 30


class ShotPlanFailure(RuntimeError):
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

    expected_output = get_artifacts_dir(run_id) / MODULE_NAME
    if output_dir != expected_output:
        logger.warning("output-dir differs from canonical artifacts path: %s", expected_output)

    manifest: JsonDict = {}
    manifest_path = Path(input_manifest).expanduser().resolve()
    try:
        manifest = _load_manifest(manifest_path)
        if force:
            _clean_outputs(output_dir)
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
    except ShotPlanFailure as exc:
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
            code="SHOT_PLAN_UNEXPECTED",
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

    attempt = _as_int(manifest.get("attempt"), default=1)
    params = _as_dict(manifest.get("params"))
    inputs = _as_inputs(manifest.get("inputs"))
    inputs_hash = _manifest_inputs_hash(manifest)

    min_confidence = _as_float(params.get("min_confidence"), default=0.3)
    coverage_threshold = _as_float(params.get("coverage_threshold"), default=0.95)
    max_reuse_penalty = _as_float(params.get("max_reuse_penalty"), default=0.2)

    shot_plan_path = output_dir / "shot-plan.json"
    if resume and shot_plan_path.exists():
        existing_result = _try_resume(output_dir=output_dir, inputs_hash=inputs_hash, logger=logger)
        if existing_result is not None:
            return existing_result

    scene_index_item = _find_input(inputs, role="scene_index")
    script_segments_item = _find_input(inputs, role="script_segments")
    voiceover_timestamps_item = _find_input(inputs, role="voiceover_timestamps")
    narrative_item = _find_optional_input(inputs, role="narrative_constraints")
    content_profile_item = _find_optional_input(inputs, role="content_profile")

    scene_index_path = _resolve_input_path(_as_str(scene_index_item.get("path"), default=""))
    script_segments_path = _resolve_input_path(
        _as_str(script_segments_item.get("path"), default="")
    )
    voiceover_timestamps_path = _resolve_input_path(
        _as_str(voiceover_timestamps_item.get("path"), default="")
    )
    narrative_path = None
    content_profile_path = None
    if narrative_item is not None:
        narrative_raw_path = _as_str(narrative_item.get("path"), default="")
        if narrative_raw_path:
            narrative_path = _resolve_input_path(narrative_raw_path)
    if content_profile_item is not None:
        content_profile_raw_path = _as_str(content_profile_item.get("path"), default="")
        if content_profile_raw_path:
            content_profile_path = _resolve_input_path(content_profile_raw_path)

    _ensure_input_exists(path=scene_index_path, role="scene_index")
    _ensure_input_exists(path=script_segments_path, role="script_segments")
    _ensure_input_exists(path=voiceover_timestamps_path, role="voiceover_timestamps")
    if narrative_path is not None:
        _ensure_input_exists(path=narrative_path, role="narrative_constraints")
    if content_profile_path is not None:
        _ensure_input_exists(path=content_profile_path, role="content_profile")

    _ensure_sha_if_present(item=scene_index_item, path=scene_index_path)
    _ensure_sha_if_present(item=script_segments_item, path=script_segments_path)
    _ensure_sha_if_present(item=voiceover_timestamps_item, path=voiceover_timestamps_path)
    if narrative_item is not None and narrative_path is not None:
        _ensure_sha_if_present(item=narrative_item, path=narrative_path)
    if content_profile_item is not None and content_profile_path is not None:
        _ensure_sha_if_present(item=content_profile_item, path=content_profile_path)

    scene_index = _load_json_object(scene_index_path, role="scene_index")
    script_payload = _load_json_object(script_segments_path, role="script_segments")
    voiceover_timestamps_payload = _load_json_object(
        voiceover_timestamps_path,
        role="voiceover_timestamps",
    )
    narrative_constraints = (
        _load_json_object(narrative_path, role="narrative_constraints") if narrative_path else {}
    )
    content_profile = (
        _load_json_object(content_profile_path, role="content_profile")
        if content_profile_path
        else {}
    )

    script_segments = _extract_segments(script_payload)
    voiceover_timestamps = _extract_voiceover_segments(voiceover_timestamps_payload)
    if not script_segments:
        raise ShotPlanFailure(
            code="SHOT_PLAN_INVALID_INPUT",
            tier="unrecoverable",
            message="script_segments is empty",
            details={"role": "script_segments"},
        )
    _ensure_segment_bindings(script_segments)

    plan = create_shot_plan(
        script_segments,
        scene_index,
        {
            "min_confidence": min_confidence,
            "coverage_threshold": coverage_threshold,
            "max_reuse_penalty": max_reuse_penalty,
            "beat_markers": _as_list(_as_dict(narrative_constraints).get("beat_markers")),
            "target_cuts_per_min": _target_cuts_per_min(content_profile),
        },
        logger,
        voiceover_timestamps=voiceover_timestamps,
    )

    is_degraded = bool(plan.get("degraded", False))

    for raw_a in _as_list(plan.get("assignments")):
        a = _as_dict(raw_a)
        seg_id = _as_str(a.get("segment_id"), default="?")
        shot_dicts = [_as_dict(s) for s in _as_list(a.get("shots"))]
        seq_ids = [
            _as_str(s.get("original_sequence_id", s.get("sequence_id")), default="?")
            for s in shot_dicts
        ]
        verified = sum(1 for s in shot_dicts if s.get("source_verified"))
        fallbacks = sum(1 for s in shot_dicts if s.get("fallback_applied"))
        logger.info(
            "Segment %s: %d shots seq=%s verified=%d fallback=%d",
            seg_id,
            len(shot_dicts),
            seq_ids,
            verified,
            fallbacks,
        )
    logger.info(
        "Plan summary: segments=%d shots=%d coverage=%.1f%% verified=%.1f%% max_gap=%.1fs",
        _as_int(plan.get("total_segments"), default=0),
        _as_int(plan.get("total_shots_assigned"), default=0),
        _as_float(plan.get("coverage_pct"), default=0.0),
        _as_float(plan.get("source_verified_pct"), default=0.0),
        _as_float(plan.get("max_source_gap_sec"), default=0.0),
    )

    _write_json(shot_plan_path, plan)

    outputs: list[JsonDict] = [
        {
            "role": "shot_plan",
            "path": "shot-plan.json",
            "sha256": file_sha256(shot_plan_path),
        }
    ]

    total_shots = _as_int(plan.get("total_shots_assigned"), default=0)
    fallback_count = _as_int(
        _as_dict(plan.get("route_breakdown")).get("fallback_substitution"), default=0
    )
    fallback_ratio_pct = round(fallback_count / total_shots * 100.0, 2) if total_shots > 0 else 0.0
    fallback_applied_count = _as_int(plan.get("fallback_applied_count"), default=0)
    fallback_applied_pct = (
        round(fallback_applied_count / total_shots * 100.0, 2) if total_shots > 0 else 0.0
    )

    result_metrics: JsonDict = {
        "total_segments": _as_int(plan.get("total_segments"), default=0),
        "total_shots_assigned": total_shots,
        "coverage_pct": _as_float(plan.get("coverage_pct"), default=0.0),
        "avg_confidence": _as_float(plan.get("avg_confidence"), default=0.0),
        "key_beat_candidate_segments": _as_int(plan.get("key_beat_candidate_segments"), default=0),
        "key_beat_candidate_coverage_pct": _as_float(
            plan.get("key_beat_candidate_coverage_pct"), default=0.0
        ),
        "bridge_candidate_count": _as_int(plan.get("bridge_candidate_count"), default=0),
        "bridge_candidate_density": _as_float(plan.get("bridge_candidate_density"), default=0.0),
        "literal_candidate_segments": _as_int(plan.get("literal_candidate_segments"), default=0),
        "literal_candidate_coverage_pct": _as_float(
            plan.get("literal_candidate_coverage_pct"), default=0.0
        ),
        "subtitle_anchor_count": _as_int(
            _as_dict(plan.get("route_breakdown")).get("verified_direct"), default=0
        ),
        "source_verified_pct": _as_float(plan.get("source_verified_pct"), default=0.0),
        "fallback_applied_count": fallback_applied_count,
        "fallback_applied_pct": fallback_applied_pct,
        "fallback_count": fallback_count,
        "fallback_ratio_pct": fallback_ratio_pct,
        "reuse_count": _as_int(plan.get("reuse_count"), default=0),
        "source_span_sec": _as_float(plan.get("source_span_sec"), default=0.0),
        "source_span_pct": _as_float(plan.get("source_span_pct"), default=0.0),
        "source_coverage_sec": _as_float(plan.get("source_coverage_sec"), default=0.0),
        "source_coverage_pct": _as_float(plan.get("source_coverage_pct"), default=0.0),
        "max_source_gap_sec": _as_float(plan.get("max_source_gap_sec"), default=0.0),
        "source_end_gap_sec": _as_float(plan.get("source_end_gap_sec"), default=0.0),
        "source_end_sec": _as_float(plan.get("source_end_sec"), default=0.0),
        "min_inter_shot_gap_sec": _as_float(plan.get("min_inter_shot_gap_sec"), default=0.0),
        "per_segment_min_source_coverage": _as_float(
            plan.get("per_segment_min_source_coverage"), default=0.0
        ),
        "unique_window_count": _as_int(plan.get("unique_window_count"), default=0),
        "unique_window_ratio": _as_float(plan.get("unique_window_ratio"), default=0.0),
        "content_profile_type": _as_str(content_profile.get("content_type"), default=""),
        "degraded": is_degraded,
        "processing_time_sec": 0.0,
    }

    provenance: JsonDict = {
        "tool_versions": {},
        "contracts_version": "1.0",
        "hostname": socket.gethostname(),
    }

    if is_degraded:
        raise ShotPlanFailure(
            code="SHOT_PLAN_LOW_COVERAGE",
            tier="degradable",
            message=(
                f"Coverage {result_metrics['coverage_pct']} below threshold {coverage_threshold}"
            ),
            details={
                "outputs": outputs,
                "metrics": result_metrics,
                "provenance": provenance,
            },
        )

    return {
        "schema_version": "1.0",
        "ok": True,
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": str(manifest.get("run_id", run_id)),
        "attempt": attempt,
        "inputs_hash": inputs_hash,
        "outputs": outputs,
        "metrics": result_metrics,
        "provenance": provenance,
        "error": None,
    }


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if _as_str(manifest.get("module_name"), default="") != MODULE_NAME:
        raise ShotPlanFailure(
            code="SHOT_PLAN_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest module_name mismatch",
            details={"expected": MODULE_NAME},
        )

    roles = {_as_str(item.get("role"), default="") for item in _as_inputs(manifest.get("inputs"))}
    required = {"scene_index", "script_segments"}
    required.add("voiceover_timestamps")
    if not required.issubset(roles):
        raise ShotPlanFailure(
            code="SHOT_PLAN_INVALID_MANIFEST",
            tier="unrecoverable",
            message="inputs missing required roles",
            details={"required": sorted(required), "actual": sorted(roles)},
        )


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists() or not path.is_file():
        raise ShotPlanFailure(
            code="SHOT_PLAN_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Input manifest not found: {path}",
        )
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise ShotPlanFailure(
            code="SHOT_PLAN_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input manifest must be a JSON object",
        )
    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:
        raise ShotPlanFailure(
            code="SHOT_PLAN_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest schema validation failed: {exc}",
        ) from exc
    return manifest


def _try_resume(*, output_dir: Path, inputs_hash: str, logger: logging.Logger) -> JsonDict | None:
    result_path = output_dir / "result.json"
    if not result_path.exists():
        return None
    try:
        with result_path.open("r", encoding="utf-8") as f:
            result = cast(JsonDict, json.load(f))
    except Exception:
        return None
    if _as_str(result.get("inputs_hash"), default="") != inputs_hash:
        return None
    logger.info("Resume hit: inputs_hash matched, skipping execution")
    return result


def _load_json_object(path: Path, *, role: str) -> JsonDict:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = cast(object, json.load(f))
    except Exception as exc:
        raise ShotPlanFailure(
            code="SHOT_PLAN_INVALID_INPUT",
            tier="unrecoverable",
            message=f"Failed to parse {role}",
            details={"path": str(path), "error": str(exc)},
        ) from exc
    if not isinstance(data, dict):
        raise ShotPlanFailure(
            code="SHOT_PLAN_INVALID_INPUT",
            tier="unrecoverable",
            message=f"{role} must be a JSON object",
            details={"path": str(path)},
        )
    return cast(JsonDict, data)


def _extract_segments(payload: JsonDict) -> list[JsonDict]:
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list):
        return []
    result: list[JsonDict] = []
    for item in cast(list[object], raw_segments):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


def _extract_voiceover_segments(payload: JsonDict) -> list[JsonDict]:
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list):
        return []
    result: list[JsonDict] = []
    for item in cast(list[object], raw_segments):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


def _as_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in cast(list[object], value):
        if isinstance(item, str) and item.strip():
            result.append(item.strip())
    return result


def _ensure_segment_bindings(segments: list[JsonDict]) -> None:
    for segment in segments:
        segment_id = _as_str(segment.get("id"), default="unknown")
        chapter_id = _as_str(segment.get("chapter_id"), default="")
        if not chapter_id:
            raise ShotPlanFailure(
                code="SHOT_PLAN_INVALID_INPUT",
                tier="unrecoverable",
                message="script segment missing chapter_id",
                details={"segment_id": segment_id},
            )

        time_range = _as_dict(segment.get("time_range"))
        start = _as_float(time_range.get("start"), default=0.0)
        end = _as_float(time_range.get("end"), default=0.0)
        sequence_id_range = _as_str_list(segment.get("sequence_id_range"))
        if not sequence_id_range and end <= start:
            raise ShotPlanFailure(
                code="SHOT_PLAN_INVALID_INPUT",
                tier="unrecoverable",
                message="script segment missing source binding",
                details={"segment_id": segment_id, "chapter_id": chapter_id},
            )


def _find_input(inputs: list[JsonDict], *, role: str) -> JsonDict:
    for item in inputs:
        if item.get("role") == role and isinstance(item.get("path"), str):
            return item
    raise ShotPlanFailure(
        code="SHOT_PLAN_INVALID_MANIFEST",
        tier="unrecoverable",
        message="Input role missing or path invalid",
        details={"role": role},
    )


def _find_optional_input(inputs: list[JsonDict], *, role: str) -> JsonDict | None:
    for item in inputs:
        if item.get("role") == role:
            return item
    return None


def _target_cuts_per_min(content_profile: JsonDict) -> float:
    parameters = _as_dict(content_profile.get("parameters"))
    cuts_per_min = _as_dict(parameters.get("cuts_per_min"))
    minimum = _as_float(cuts_per_min.get("min"), default=0.0)
    maximum = _as_float(cuts_per_min.get("max"), default=0.0)
    if minimum > 0.0 and maximum >= minimum:
        return (minimum + maximum) / 2.0
    return 8.0


def _resolve_input_path(path_text: str) -> Path:
    path = Path(path_text).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (PROJECT_ROOT / path).resolve()


def _ensure_input_exists(*, path: Path, role: str) -> None:
    if not path.exists() or not path.is_file():
        raise ShotPlanFailure(
            code="SHOT_PLAN_FILE_NOT_FOUND",
            tier="unrecoverable",
            message="Input file not found",
            details={"role": role, "path": str(path)},
        )


def _ensure_sha_if_present(*, item: JsonDict, path: Path) -> None:
    expected = item.get("sha256")
    if not isinstance(expected, str) or not expected:
        return
    actual = file_sha256(path)
    if actual != expected:
        raise ShotPlanFailure(
            code="SHOT_PLAN_SHA256_MISMATCH",
            tier="unrecoverable",
            message="Input sha256 mismatch",
            details={"path": str(path), "expected": expected, "actual": actual},
        )


def _manifest_inputs_hash(manifest: JsonDict) -> str:
    encoded = json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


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
    outputs = (
        cast(list[JsonDict], details.get("outputs", []))
        if isinstance(details.get("outputs"), list)
        else []
    )
    metrics = (
        cast(JsonDict, details.get("metrics", {}))
        if isinstance(details.get("metrics"), dict)
        else {}
    )
    provenance = (
        cast(JsonDict, details.get("provenance", {}))
        if isinstance(details.get("provenance"), dict)
        else {}
    )
    error_details = dict(details)
    _ = error_details.pop("outputs", None)
    _ = error_details.pop("metrics", None)
    _ = error_details.pop("provenance", None)

    return {
        "schema_version": "1.0",
        "ok": False,
        "module_name": str(manifest.get("module_name", MODULE_NAME)),
        "module_version": str(manifest.get("module_version", MODULE_VERSION)),
        "run_id": str(manifest.get("run_id", run_id)),
        "attempt": attempt,
        "inputs_hash": _manifest_inputs_hash(manifest) if manifest else "",
        "outputs": outputs,
        "metrics": metrics,
        "provenance": provenance,
        "error": {
            "code": code,
            "tier": tier,
            "message": message,
            "details": error_details,
        },
        "processing_time_sec": round(processing_time, 3),
    }


def _tier_to_exit_code(tier: str) -> int:
    if tier == "degradable":
        return EXIT_DEGRADED
    return EXIT_UNRECOVERABLE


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


def _write_json(path: Path, payload: JsonDict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


def _clean_outputs(output_dir: Path) -> None:
    for file_name in ("result.json", "shot-plan.json"):
        target = output_dir / file_name
        if target.exists() and target.is_file():
            target.unlink()
    work_dir = output_dir / "work"
    if work_dir.exists() and work_dir.is_dir():
        shutil.rmtree(work_dir)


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


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


def _as_inputs(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    result: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


def _as_list(value: object) -> list[object]:
    if isinstance(value, list):
        return cast(list[object], value)
    return []


if __name__ == "__main__":
    raise SystemExit(main())
