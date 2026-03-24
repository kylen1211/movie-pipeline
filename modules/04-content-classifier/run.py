from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
import time
from pathlib import Path
from typing import Any, cast

from movie_pipeline.core.events import append_event
from movie_pipeline.core.hashing import file_sha256
from movie_pipeline.core.log import get_logger
from movie_pipeline.core.paths import get_run_dir
from movie_pipeline.core.result import write_result
from movie_pipeline.core.schema import validate_manifest

JsonDict = dict[str, object]

MODULE_NAME = "04-content-classifier"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_UNRECOVERABLE = 30

_classifier_module = importlib.import_module("lib.classifier")
_parameter_map_module = importlib.import_module("lib.parameter_map")

classify = cast(Any, getattr(_classifier_module, "classify"))
get_gate_overrides = cast(Any, getattr(_parameter_map_module, "get_gate_overrides"))
get_parameters = cast(Any, getattr(_parameter_map_module, "get_parameters"))


class ClassifierFailure(RuntimeError):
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
    return parser


def main(argv: list[str] | None = None) -> int:
    start_ts = time.perf_counter()
    args = build_parser().parse_args(argv)
    run_id = cast(str, args.run_id)
    output_dir = Path(cast(str, args.output_dir)).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    logger = _build_logger(run_id=run_id)
    logger.info("Starting %s", MODULE_NAME)
    append_event(run_id, {"event": "module_start", "module": MODULE_NAME})

    manifest: JsonDict = {}
    manifest_path = Path(cast(str, args.input_manifest)).expanduser().resolve()
    try:
        manifest = _load_manifest(manifest_path)
        result = _execute(manifest=manifest, output_dir=output_dir, run_id=run_id)
        result["processing_time_sec"] = round(time.perf_counter() - start_ts, 3)
        _ = write_result(output_dir, result)
        logger.info("%s completed", MODULE_NAME)
        return EXIT_SUCCESS
    except ClassifierFailure as exc:
        logger.error("%s failed: %s", exc.code, exc.message)
        failure = _build_failure_result(
            manifest=manifest,
            run_id=run_id,
            processing_time=round(time.perf_counter() - start_ts, 3),
            code=exc.code,
            tier=exc.tier,
            message=exc.message,
            details=exc.details,
        )
        _ = write_result(output_dir, failure)
        return EXIT_UNRECOVERABLE
    except Exception as exc:
        logger.exception("Unexpected error in %s: %s", MODULE_NAME, exc)
        failure = _build_failure_result(
            manifest=manifest,
            run_id=run_id,
            processing_time=round(time.perf_counter() - start_ts, 3),
            code="CONTENT_CLASSIFIER_UNEXPECTED",
            tier="unrecoverable",
            message=f"Unexpected error: {exc}",
            details={"error_type": type(exc).__name__},
        )
        _ = write_result(output_dir, failure)
        return EXIT_UNRECOVERABLE


def _execute(*, manifest: JsonDict, output_dir: Path, run_id: str) -> JsonDict:
    _validate_manifest_contract(manifest)
    inputs = _as_inputs(manifest.get("inputs"))

    metadata_item = _find_input(inputs, role="media_metadata")
    analysis_item = _find_input(inputs, role="analysis_result")

    metadata_path = _resolve_input_path(run_id, _as_str(metadata_item.get("path")))
    analysis_path = _resolve_input_path(run_id, _as_str(analysis_item.get("path")))
    _ensure_input_exists(metadata_path, role="media_metadata")
    _ensure_input_exists(analysis_path, role="analysis_result")
    _ensure_expected_module(metadata_path, expected_module="00-media-ingest")
    _ensure_expected_module(analysis_path, expected_module="03-note-taking")

    metadata = _load_json_object(metadata_path)
    analysis_result = _load_json_object(analysis_path)

    duration_sec = _read_number(metadata, ["source", "duration_sec"])
    shot_count = int(_read_number(analysis_result, ["metrics", "shot_count"]))
    asr_coverage_ratio = _read_number(analysis_result, ["metrics", "asr_coverage_ratio"])
    sequence_count = int(_read_number(analysis_result, ["metrics", "sequence_count"]))
    asr_segment_count = int(_read_number(analysis_result, ["metrics", "asr_segment_count"]))
    asr_model = _read_string(analysis_result, ["metrics", "asr_model"], default="unknown")

    classified = classify(
        asr_coverage_ratio=asr_coverage_ratio,
        shot_count=shot_count,
        duration_sec=duration_sec,
    )
    parameters = get_parameters(classified.content_type)
    gate_overrides = get_gate_overrides(
        classified.content_type,
        analysis_result=analysis_result,
        dialogue_density=classified.dialogue_density,
        visual_pace_category=classified.visual_pace_category,
    )

    compression_mid = (
        parameters["compression_ratio"]["min"] + parameters["compression_ratio"]["max"]
    ) / 2
    target_duration_sec = max(60.0, min(900.0, duration_sec * compression_mid))
    voiceover_coverage_max = float(parameters["voiceover_coverage"]["max"])

    profile = {
        "schema_version": "1.1",
        "content_type": classified.content_type,
        "classification": {
            "dialogue_density": classified.dialogue_density,
            "visual_pace": classified.visual_pace,
            "dialogue_density_threshold": [0.10, 0.50],
            "visual_pace_category": classified.visual_pace_category,
            "asr_model": asr_model,
            "shot_count": shot_count,
            "sequence_count": sequence_count,
            "asr_segment_count": asr_segment_count,
        },
        "parameters": parameters,
        "gate_overrides": gate_overrides,
        "prompt_template_id": classified.content_type,
        "budget_constraints": {
            "target_duration_sec": round(target_duration_sec, 1),
            "voiceover_coverage_max": voiceover_coverage_max,
        },
    }
    profile_path = output_dir / "content_profile.json"
    profile_path.write_text(
        json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    return {
        "schema_version": "1.0",
        "ok": True,
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": run_id,
        "attempt": _as_int(manifest.get("attempt"), default=1),
        "inputs_hash": _manifest_inputs_hash(manifest),
        "outputs": [
            {
                "role": "content_profile",
                "path": "content_profile.json",
                "sha256": file_sha256(profile_path),
                "contract": "content-profile.schema.json",
            }
        ],
        "metrics": {
            "content_type": classified.content_type,
            "dialogue_density": classified.dialogue_density,
            "visual_pace": classified.visual_pace,
            "visual_pace_category": classified.visual_pace_category,
            "parameters_generated": True,
            "prompt_template_id": classified.content_type,
            "target_duration_sec": round(target_duration_sec, 1),
            "voiceover_coverage_max": voiceover_coverage_max,
        },
        "provenance": {
            "contracts_version": _read_contracts_version(manifest),
        },
        "error": None,
    }


def _build_logger(*, run_id: str) -> logging.Logger:
    return get_logger(f"{MODULE_NAME}:{run_id}")


def _load_manifest(path: Path) -> JsonDict:
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise ValueError(f"Manifest is not a JSON object: {path}")
    manifest = cast(JsonDict, data)
    validate_manifest(manifest)
    return manifest


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if _as_str(manifest.get("module_name")) != MODULE_NAME:
        raise ClassifierFailure(
            code="CONTENT_CLASSIFIER_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"manifest.module_name must be {MODULE_NAME}",
        )


def _find_input(inputs: list[JsonDict], *, role: str) -> JsonDict:
    for item in inputs:
        if _as_str(item.get("role")) == role:
            return item
    raise ClassifierFailure(
        code="CONTENT_CLASSIFIER_INPUT_MISSING",
        tier="unrecoverable",
        message=f"Missing required input role: {role}",
    )


def _resolve_input_path(run_id: str, path_text: str) -> Path:
    path = Path(path_text).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (get_run_dir(run_id) / path).resolve()


def _ensure_input_exists(path: Path, *, role: str) -> None:
    if not path.exists():
        raise ClassifierFailure(
            code="CONTENT_CLASSIFIER_INPUT_NOT_FOUND",
            tier="unrecoverable",
            message=f"{role} not found: {path}",
        )


def _ensure_expected_module(path: Path, *, expected_module: str) -> None:
    if expected_module not in path.parts:
        raise ClassifierFailure(
            code="CONTENT_CLASSIFIER_INPUT_SOURCE_MISMATCH",
            tier="unrecoverable",
            message=f"Input path does not point to expected upstream module {expected_module}: {path}",
        )


def _load_json_object(path: Path) -> JsonDict:
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise ClassifierFailure(
            code="CONTENT_CLASSIFIER_INVALID_JSON",
            tier="unrecoverable",
            message=f"JSON root must be object: {path}",
        )
    return cast(JsonDict, data)


def _read_number(data: JsonDict, path: list[str]) -> float:
    current: object = data
    for key in path:
        if not isinstance(current, dict) or key not in current:
            raise ClassifierFailure(
                code="CONTENT_CLASSIFIER_FIELD_MISSING",
                tier="unrecoverable",
                message=f"Missing field: {'.'.join(path)}",
            )
        current = current[key]
    if not isinstance(current, (int, float)):
        raise ClassifierFailure(
            code="CONTENT_CLASSIFIER_FIELD_INVALID",
            tier="unrecoverable",
            message=f"Field must be number: {'.'.join(path)}",
            details={"actual_type": type(current).__name__},
        )
    return float(current)


def _read_string(data: JsonDict, path: list[str], *, default: str) -> str:
    current: object = data
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current if isinstance(current, str) else default


def _as_inputs(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        raise ClassifierFailure(
            code="CONTENT_CLASSIFIER_INVALID_MANIFEST",
            tier="unrecoverable",
            message="manifest.inputs must be a list",
        )
    items: list[JsonDict] = []
    for item in value:
        if not isinstance(item, dict):
            raise ClassifierFailure(
                code="CONTENT_CLASSIFIER_INVALID_MANIFEST",
                tier="unrecoverable",
                message="manifest.inputs entries must be objects",
            )
        items.append(cast(JsonDict, item))
    return items


def _as_int(value: object, *, default: int) -> int:
    if isinstance(value, int):
        return value
    return default


def _as_str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _manifest_inputs_hash(manifest: JsonDict) -> str:
    payload = json.dumps(manifest.get("inputs", []), sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _read_contracts_version(manifest: JsonDict) -> str:
    versions = manifest.get("contract_versions")
    if not isinstance(versions, dict):
        return ""
    return (
        versions.get("content_profile", "")
        if isinstance(versions.get("content_profile", ""), str)
        else ""
    )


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
    return {
        "schema_version": "1.0",
        "ok": False,
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": run_id,
        "attempt": _as_int(manifest.get("attempt"), default=1),
        "inputs_hash": _manifest_inputs_hash(manifest) if manifest else "",
        "outputs": [],
        "metrics": {"parameters_generated": False},
        "provenance": {"contracts_version": _read_contracts_version(manifest)},
        "error": {
            "code": code,
            "tier": tier,
            "message": message,
            "details": details,
        },
        "processing_time_sec": processing_time,
    }


if __name__ == "__main__":
    raise SystemExit(main())
