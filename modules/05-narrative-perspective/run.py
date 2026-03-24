from __future__ import annotations

# Author: Jimi

import argparse
import hashlib
import importlib
import json
import logging
import os
import shutil
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Callable, Protocol, cast

from movie_pipeline.core.events import append_event
from movie_pipeline.core.hashing import file_sha256
from movie_pipeline.core.log import get_logger
from movie_pipeline.core.paths import PROJECT_ROOT, get_artifacts_dir, get_run_dir
from movie_pipeline.core.result import write_result
from movie_pipeline.core.schema import validate_manifest

JsonDict = dict[str, object]


class _NarrativeTemplateData(Protocol):
    template_id: str
    template_name: str
    template_description: str
    allowed_hook_type: list[str]
    allowed_tension_source: list[str]
    allowed_climax_positioning: list[str]
    allowed_closing_callback: list[str]
    default_hook_type: str
    default_tension_source: str
    default_climax_positioning: str
    default_closing_callback: str
    default_person: str
    default_humor_cap: int


class _ValidateRuleCheckData(Protocol):
    passed: bool
    reason: str | None


class _ValidateResultData(Protocol):
    rule_checks: dict[str, _ValidateRuleCheckData]
    overall_passed: bool
    needs_review: bool
    warnings: list[str]


class _BeatCheckResultData(Protocol):
    valid_markers: list[JsonDict]
    invalid_markers: list[JsonDict]
    all_valid: bool


class _SchemaValidationError(Protocol):
    path: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_SchemaValidationError]: ...


class _SchemaValidatorFactory(Protocol):
    def __call__(self, schema: object) -> _SchemaValidator: ...


_templates_module = importlib.import_module("lib.templates")
_generator_module = importlib.import_module("lib.generator")
_validator_module = importlib.import_module("lib.validator")
_beat_checker_module = importlib.import_module("lib.beat_checker")
_text_control_module = importlib.import_module("lib.text_control")

get_template = cast(
    Callable[[str], _NarrativeTemplateData | None],
    getattr(_templates_module, "get_template"),
)
render_prompt = cast(
    Callable[[Path, dict[str, object]], list[JsonDict]], getattr(_generator_module, "render_prompt")
)
call_llm = cast(Callable[[Path, Path], JsonDict], getattr(_generator_module, "call_llm"))
parse_llm_output = cast(
    Callable[[str], JsonDict | None], getattr(_generator_module, "parse_llm_output")
)
build_request_payload = cast(
    Callable[..., JsonDict], getattr(_generator_module, "build_request_payload")
)
compute_cache_key = cast(Callable[..., str], getattr(_generator_module, "compute_cache_key"))
compute_params_hash = cast(
    Callable[[JsonDict], str], getattr(_generator_module, "compute_params_hash")
)
validate_constraints = cast(
    Callable[[JsonDict, _NarrativeTemplateData, JsonDict], _ValidateResultData],
    getattr(_validator_module, "validate_constraints"),
)
check_beat_markers = cast(
    Callable[[list[JsonDict], frozenset[str], float], _BeatCheckResultData],
    getattr(_beat_checker_module, "check_beat_markers"),
)
generate_fallback_markers = cast(
    Callable[[list[JsonDict]], list[JsonDict]],
    getattr(_beat_checker_module, "generate_fallback_markers"),
)
derive_text_control_profile = cast(
    Callable[[JsonDict], JsonDict],
    getattr(_text_control_module, "derive_text_control_profile"),
)

MODULE_NAME = "05-narrative-perspective"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_DEGRADED = 20
EXIT_UNRECOVERABLE = 30


class NarrativePerspectiveFailure(RuntimeError):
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
            _clean_outputs(output_dir=output_dir, run_id=run_id)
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
    except NarrativePerspectiveFailure as exc:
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
            code="NARR_UNEXPECTED",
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

    template_id = _as_str(params.get("template_id"), default="")
    language = _as_str(params.get("language"), default="en")
    temperature = _as_float(params.get("temperature"), default=0.7)
    max_tokens = _as_int(params.get("max_tokens"), default=4000)
    humor_density_cap = _as_int(params.get("humor_density_cap"), default=2)
    spoiler_strategy = _as_str(params.get("spoiler_strategy"), default="hint_only")
    model_id = _as_str(params.get("model_id"), default="") or "default"
    max_retries = max(0, _as_int(params.get("max_retries"), default=2))

    scene_index_item = _find_input(inputs, role="scene_index")
    media_metadata_item = _find_input(inputs, role="media_metadata")
    movie_outline_item = _find_input(inputs, role="movie_outline")

    scene_index_path = _resolve_input_path(cast(str, scene_index_item["path"]))
    media_metadata_path = _resolve_input_path(cast(str, media_metadata_item["path"]))
    movie_outline_path = _resolve_input_path(cast(str, movie_outline_item["path"]))

    _ensure_input_exists(path=scene_index_path, role="scene_index")
    _ensure_input_exists(path=media_metadata_path, role="media_metadata")
    _ensure_input_exists(path=movie_outline_path, role="movie_outline")
    _ensure_sha_if_present(item=scene_index_item, path=scene_index_path)
    _ensure_sha_if_present(item=media_metadata_item, path=media_metadata_path)
    _ensure_sha_if_present(item=movie_outline_item, path=movie_outline_path)

    optional_context = _load_optional_inputs(inputs=inputs)
    scene_index_data = _load_json_file(scene_index_path)
    media_metadata = _load_json_file(media_metadata_path)
    outline_text = movie_outline_path.read_text(encoding="utf-8").strip()
    if not outline_text:
        raise NarrativePerspectiveFailure(
            code="NARR_INPUT_MISSING",
            tier="unrecoverable",
            message="movie_outline is empty",
            details={"path": str(movie_outline_path)},
        )

    sequences = _as_inputs(scene_index_data.get("sequences"))
    sequence_ids = _collect_sequence_ids(sequences)
    total_duration_sec = _extract_total_duration_sec(media_metadata)

    template = get_template(template_id)
    if template is None:
        raise NarrativePerspectiveFailure(
            code="NARR_TEMPLATE_NOT_FOUND",
            tier="unrecoverable",
            message="template_id not found",
            details={"template_id": template_id},
        )

    prompt_path = PROJECT_ROOT / "prompts" / MODULE_NAME / "prompt.md"
    output_schema_path = PROJECT_ROOT / "prompts" / MODULE_NAME / "output.schema.json"
    product_schema_path = PROJECT_ROOT / "contracts" / "narrative-constraints.schema.json"

    params_hash = compute_params_hash(params)
    prompt_hash = _sha256_prefixed(file_sha256(prompt_path))
    output_schema_hash = _sha256_prefixed(file_sha256(output_schema_path))
    cache_key = compute_cache_key(
        inputs_hash=inputs_hash,
        prompt_hash=prompt_hash,
        output_schema_hash=output_schema_hash,
        model_id=model_id,
        params_hash=params_hash,
    )

    llm_root = get_artifacts_dir(run_id) / "llm" / MODULE_NAME
    llm_root.mkdir(parents=True, exist_ok=True)
    cache_key_file = llm_root / "cache_key.txt"

    if resume:
        resumed_result = _try_resume_result(
            output_dir=output_dir,
            cache_key=cache_key,
            cache_key_file=cache_key_file,
            manifest=manifest,
            run_id=run_id,
            attempt=attempt,
            inputs_hash=inputs_hash,
            model_id=model_id,
            prompt_hash=prompt_hash,
            output_schema_hash=output_schema_hash,
            logger=logger,
        )
        if resumed_result is not None:
            return resumed_result

    output_schema_text = output_schema_path.read_text(encoding="utf-8")
    sequences_summary = _build_sequences_summary(sequences)

    llm_calls = 0
    total_tokens_in = 0
    total_tokens_out = 0
    generation_logs: list[JsonDict] = []
    parsed: JsonDict | None = None
    raw_text = ""
    validation_result: _ValidateResultData | None = None

    for retry_index in range(max_retries + 1):
        attempt_dir = (
            llm_root / "attempt_000"
            if retry_index == 0
            else llm_root / f"attempt_000_retry_{retry_index}"
        )
        attempt_dir.mkdir(parents=True, exist_ok=True)

        variables: JsonDict = {
            "template_id": template.template_id,
            "template_name": template.template_name,
            "template_description": template.template_description,
            "default_hook_type": template.default_hook_type,
            "default_tension_source": template.default_tension_source,
            "default_climax_positioning": template.default_climax_positioning,
            "default_closing_callback": template.default_closing_callback,
            "language": language,
            "humor_density_cap": max(0, min(5, humor_density_cap)),
            "spoiler_strategy": spoiler_strategy,
            "movie_title": _extract_movie_title(media_metadata),
            "movie_duration_min": _extract_movie_duration_min(media_metadata),
            "movie_outline": outline_text,
            "sequences_summary": sequences_summary,
            "topic_summary": _as_str(optional_context.get("topic_report"), default=""),
            "knowledge_summary": _as_str(optional_context.get("knowledge_base"), default=""),
            "output_schema": output_schema_text,
        }

        try:
            messages = render_prompt(prompt_path, variables)
        except Exception as exc:
            raise NarrativePerspectiveFailure(
                code="NARR_PROMPT_RENDER_FAILED",
                tier="unrecoverable",
                message="Failed to render prompt",
                details={"error": str(exc)},
            ) from exc

        request_payload = build_request_payload(
            model_id=model_id,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            prompt_hash=prompt_hash,
            output_schema_hash=output_schema_hash,
            variables=variables,
            params_hash=params_hash,
            inputs_hash=inputs_hash,
        )

        request_path = attempt_dir / "request.json"
        response_path = attempt_dir / "response.json"
        raw_path = attempt_dir / "raw.txt"
        parsed_path = attempt_dir / "parsed.json"
        validate_path = attempt_dir / "validate.json"

        _write_json(request_path, request_payload)

        try:
            response = call_llm(request_path, response_path)
        except Exception as exc:
            llm_source = (
                "LLM_RESPONSE_FILE"
                if os.getenv("LLM_RESPONSE_FILE", "").strip()
                else "LLM_CALLBACK"
            )
            raise NarrativePerspectiveFailure(
                code="NARR_LM_CALL_FAILED",
                tier="retryable",
                message=f"LLM call failed (source: {llm_source})",
                details={"retry": retry_index, "error": str(exc)},
            ) from exc

        llm_calls += 1
        usage = _as_dict(response.get("usage"))
        total_tokens_in += _as_int(usage.get("input_tokens"), default=0)
        total_tokens_out += _as_int(usage.get("output_tokens"), default=0)
        raw_text = _as_str(response.get("raw_text"), default="")
        _write_text(raw_path, raw_text)

        parsed = parse_llm_output(raw_text)
        if parsed is None:
            generation_logs.append(
                {
                    "retry": retry_index,
                    "dir": attempt_dir.name,
                    "parse_ok": False,
                    "validation_passed": False,
                }
            )
            if retry_index >= max_retries:
                raise NarrativePerspectiveFailure(
                    code="NARR_LM_PARSE_FAILED",
                    tier="retryable",
                    message="LLM output is not valid JSON",
                )
            continue

        _write_json(parsed_path, parsed)
        validation_result = validate_constraints(parsed, template, params)
        validate_payload: JsonDict = {
            "overall_passed": validation_result.overall_passed,
            "needs_review": validation_result.needs_review,
            "warnings": validation_result.warnings,
            "rule_checks": _serialize_rule_checks(validation_result.rule_checks),
        }
        _write_json(validate_path, validate_payload)

        generation_logs.append(
            {
                "retry": retry_index,
                "dir": attempt_dir.name,
                "parse_ok": True,
                "validation_passed": validation_result.overall_passed,
                "warnings": validation_result.warnings,
            }
        )

        if validation_result.overall_passed:
            break
        if retry_index < max_retries:
            # TODO(Jimi): Retry feedback injection is simplified; enrich structured feedback later.
            logger.info("Validation failed, retry=%s", retry_index + 1)
            continue

    if parsed is None:
        raise NarrativePerspectiveFailure(
            code="NARR_LM_PARSE_FAILED",
            tier="retryable",
            message="LLM output parsing failed",
        )

    constraints = _normalize_constraints(
        parsed=parsed,
        template=template,
        humor_density_cap=humor_density_cap,
        spoiler_strategy=spoiler_strategy,
    )

    needs_review = False
    validation_passed = (
        bool(validation_result.overall_passed) if validation_result is not None else False
    )
    if not validation_passed:
        logger.warning("NARR_VALIDATION_FAILED: degrade to defaults")
        constraints = _degrade_constraints(
            parsed=parsed,
            template=template,
            humor_density_cap=humor_density_cap,
            spoiler_strategy=spoiler_strategy,
            validation_result=validation_result,
        )
        needs_review = True

    marker_list = _as_inputs(constraints.get("beat_markers"))
    beat_check = check_beat_markers(marker_list, sequence_ids, total_duration_sec)
    beat_check_passed = beat_check.all_valid
    total_markers = len(marker_list)
    bound_markers = len(beat_check.valid_markers)
    beat_marker_binding_ratio = round(bound_markers / max(1, total_markers), 3)
    if not beat_check_passed:
        logger.warning("NARR_BEAT_VALIDATION_FAILED: use deterministic fallback markers")
        constraints["beat_markers"] = generate_fallback_markers(sequences)
        needs_review = True

    constraints["schema_version"] = "1.0"
    constraints["template_id"] = template.template_id
    constraints["template_name"] = template.template_name
    constraints["needs_review"] = bool(needs_review or constraints.get("needs_review", False))
    constraints["generation_metadata"] = {
        "model_id": model_id,
        "prompt_hash": prompt_hash,
        "output_schema_hash": output_schema_hash,
        "params_hash": params_hash,
    }

    # TODO(Jimi): Product schema validation is simplified; add strict validation report later.
    schema_ok = _validate_product_schema(constraints, product_schema_path)
    if not schema_ok:
        constraints["needs_review"] = True
        needs_review = True

    text_control_profile = derive_text_control_profile(constraints)

    narrative_path = output_dir / "narrative-constraints.json"
    text_control_path = output_dir / "text-control-profile.json"
    generation_log_path = output_dir / "generation-log.json"

    generation_log_payload: JsonDict = {
        "attempts": generation_logs,
        "validation_passed": validation_passed,
        "beat_check_passed": beat_check_passed,
        "invalid_beat_markers": beat_check.invalid_markers,
        "needs_review": bool(constraints.get("needs_review", False)),
        "optional_context": optional_context,
        "error_codes": {
            "validation": "NARR_VALIDATION_FAILED",
            "beat": "NARR_BEAT_VALIDATION_FAILED",
        },
    }

    _write_json(narrative_path, constraints)
    _write_json(text_control_path, text_control_profile)
    _write_json(generation_log_path, generation_log_payload)
    _write_text(cache_key_file, cache_key + "\n")

    narrative_sha = file_sha256(narrative_path)
    text_control_sha = file_sha256(text_control_path)
    generation_log_sha = file_sha256(generation_log_path)
    retries = max(0, llm_calls - 1)

    return _build_success_result(
        manifest=manifest,
        run_id=run_id,
        attempt=attempt,
        inputs_hash=inputs_hash,
        model_id=model_id,
        prompt_hash=prompt_hash,
        output_schema_hash=output_schema_hash,
        outputs=[
            {
                "role": "narrative_constraints",
                "path": "narrative-constraints.json",
                "sha256": narrative_sha,
                "contract": "narrative-constraints.schema.json",
            },
            {
                "role": "text_control_profile",
                "path": "text-control-profile.json",
                "sha256": text_control_sha,
            },
            {"role": "generation_log", "path": "generation-log.json", "sha256": generation_log_sha},
        ],
        metrics={
            "llm_calls": llm_calls,
            "total_tokens_in": total_tokens_in,
            "total_tokens_out": total_tokens_out,
            "retries": retries,
            "validation_passed": validation_passed,
            "beat_check_passed": beat_check_passed,
            "beat_marker_binding_ratio": beat_marker_binding_ratio,
            "needs_review": bool(constraints.get("needs_review", False)),
        },
    )


def _try_resume_result(
    *,
    output_dir: Path,
    cache_key: str,
    cache_key_file: Path,
    manifest: JsonDict,
    run_id: str,
    attempt: int,
    inputs_hash: str,
    model_id: str,
    prompt_hash: str,
    output_schema_hash: str,
    logger: logging.Logger,
) -> JsonDict | None:
    # TODO(Jimi): Resume logic is simplified; verify full 5-factor cache tuple in metadata later.
    narrative_path = output_dir / "narrative-constraints.json"
    text_control_path = output_dir / "text-control-profile.json"
    generation_log_path = output_dir / "generation-log.json"
    if not narrative_path.exists() or not cache_key_file.exists():
        return None
    cache_text = cache_key_file.read_text(encoding="utf-8").strip()
    if cache_text != cache_key:
        return None
    if not text_control_path.exists() or not generation_log_path.exists():
        return None
    narrative_data = _load_json_file(narrative_path)
    needs_review = bool(narrative_data.get("needs_review", False))
    logger.info("Resume hit: skip LLM call")
    return _build_success_result(
        manifest=manifest,
        run_id=run_id,
        attempt=attempt,
        inputs_hash=inputs_hash,
        model_id=model_id,
        prompt_hash=prompt_hash,
        output_schema_hash=output_schema_hash,
        outputs=[
            {
                "role": "narrative_constraints",
                "path": "narrative-constraints.json",
                "sha256": file_sha256(narrative_path),
                "contract": "narrative-constraints.schema.json",
            },
            {
                "role": "text_control_profile",
                "path": "text-control-profile.json",
                "sha256": file_sha256(text_control_path),
            },
            {
                "role": "generation_log",
                "path": "generation-log.json",
                "sha256": file_sha256(generation_log_path),
            },
        ],
        metrics={
            "llm_calls": 0,
            "total_tokens_in": 0,
            "total_tokens_out": 0,
            "retries": 0,
            "validation_passed": True,
            "beat_check_passed": True,
            "beat_marker_binding_ratio": 1.0,
            "needs_review": needs_review,
        },
    )


def _degrade_constraints(
    *,
    parsed: JsonDict,
    template: _NarrativeTemplateData,
    humor_density_cap: int,
    spoiler_strategy: str,
    validation_result: _ValidateResultData | None,
) -> JsonDict:
    claim = _as_str(parsed.get("claim"), default="").strip()
    claim_check = validation_result.rule_checks.get("claim_length") if validation_result else None
    claim_ok = bool(claim_check.passed) if claim_check is not None else len(claim) >= 20
    if not claim_ok:
        claim = (
            "This story has a high-stakes narrative arc that needs manual perspective refinement."
        )
    return {
        "claim": claim,
        "hook_type": template.default_hook_type,
        "tension_source": template.default_tension_source,
        "climax_positioning": template.default_climax_positioning,
        "closing_callback": template.default_closing_callback,
        "person": template.default_person,
        "catchphrases": _as_str_list(parsed.get("catchphrases"))[:3],
        "forbidden_topics": _as_str_list(parsed.get("forbidden_topics"))[:10],
        "humor_density_cap": max(0, min(5, humor_density_cap)),
        "spoiler_strategy": spoiler_strategy,
        "beat_markers": _as_inputs(parsed.get("beat_markers")),
        "needs_review": True,
    }


def _normalize_constraints(
    *,
    parsed: JsonDict,
    template: _NarrativeTemplateData,
    humor_density_cap: int,
    spoiler_strategy: str,
) -> JsonDict:
    return {
        "claim": _as_str(parsed.get("claim"), default="").strip(),
        "hook_type": _as_str(parsed.get("hook_type"), default=template.default_hook_type),
        "tension_source": _as_str(
            parsed.get("tension_source"), default=template.default_tension_source
        ),
        "climax_positioning": _as_str(
            parsed.get("climax_positioning"), default=template.default_climax_positioning
        ),
        "closing_callback": _as_str(
            parsed.get("closing_callback"), default=template.default_closing_callback
        ),
        "person": _as_str(parsed.get("person"), default=template.default_person),
        "catchphrases": _as_str_list(parsed.get("catchphrases"))[:3],
        "forbidden_topics": _as_str_list(parsed.get("forbidden_topics"))[:10],
        "humor_density_cap": max(
            0, min(5, _as_int(parsed.get("humor_density_cap"), default=humor_density_cap))
        ),
        "spoiler_strategy": _as_str(parsed.get("spoiler_strategy"), default=spoiler_strategy),
        "beat_markers": _as_inputs(parsed.get("beat_markers")),
        "needs_review": False,
    }


def _serialize_rule_checks(
    checks: dict[str, _ValidateRuleCheckData],
) -> JsonDict:
    payload: JsonDict = {}
    for key, item in checks.items():
        payload[key] = {"passed": bool(item.passed), "reason": item.reason}
    return payload


def _build_sequences_summary(sequences: list[JsonDict]) -> str:
    lines: list[str] = []
    for seq in sequences:
        seq_id = _as_str(seq.get("id"), default="unknown_sequence")
        start_sec = _as_float(seq.get("start_sec"), default=0.0)
        end_sec = _as_float(seq.get("end_sec"), default=0.0)
        text = f"- {seq_id}: {round(start_sec, 2)}s -> {round(end_sec, 2)}s"

        summary = _as_str(seq.get("summary"), default="").strip()
        narrative_function = _as_str(seq.get("narrative_function"), default="").strip()
        characters_value = seq.get("characters")
        characters: list[str] = []
        if isinstance(characters_value, list):
            raw_characters = cast(list[object], characters_value)
            for raw_character in raw_characters:
                if isinstance(raw_character, str):
                    character = raw_character.strip()
                    if character:
                        characters.append(character)
        emotion_tags_value = seq.get("emotion_tags")
        emotion_tags: list[str] = []
        if isinstance(emotion_tags_value, list):
            raw_emotions = cast(list[object], emotion_tags_value)
            for raw_emotion in raw_emotions:
                if isinstance(raw_emotion, str):
                    emotion = raw_emotion.strip()
                    if emotion:
                        emotion_tags.append(emotion)

        display_summary = summary or _as_str(seq.get("dialogue_summary"), default="").strip()

        parts: list[str] = []
        if narrative_function:
            parts.append(f"[{narrative_function}]")
        if display_summary:
            parts.append(display_summary[:160])
        if characters:
            parts.append(f"chars: {', '.join(characters[:5])}")
        if emotion_tags:
            parts.append(f"mood: {', '.join(emotion_tags[:3])}")

        if parts:
            text = text + " | " + " | ".join(parts)
        lines.append(text)
    return "\n".join(lines)


def _extract_total_duration_sec(media_metadata: JsonDict) -> float:
    source = _as_dict(media_metadata.get("source"))
    return max(0.0, _as_float(source.get("duration_sec"), default=0.0))


def _extract_movie_title(media_metadata: JsonDict) -> str:
    source = _as_dict(media_metadata.get("source"))
    source_path = _as_str(source.get("path"), default="")
    if source_path:
        return Path(source_path).stem
    return "Unknown Title"


def _extract_movie_duration_min(media_metadata: JsonDict) -> str:
    duration_sec = _extract_total_duration_sec(media_metadata)
    if duration_sec <= 0:
        return ""
    return str(round(duration_sec / 60.0, 2))


def _collect_sequence_ids(sequences: list[JsonDict]) -> frozenset[str]:
    ids: set[str] = set()
    for seq in sequences:
        seq_id = _as_str(seq.get("id"), default="")
        if seq_id:
            ids.add(seq_id)
    return frozenset(ids)


def _validate_product_schema(payload: JsonDict, schema_path: Path) -> bool:
    try:
        with schema_path.open("r", encoding="utf-8") as f:
            schema_data = cast(object, json.load(f))
        module = importlib.import_module("jsonschema")
        validator_factory = cast(_SchemaValidatorFactory, getattr(module, "Draft202012Validator"))
        validator = validator_factory(schema_data)
        errors = sorted(list(validator.iter_errors(payload)), key=lambda item: str(item.path))
        return len(errors) == 0
    except Exception:
        return False


def _load_optional_inputs(*, inputs: list[JsonDict]) -> JsonDict:
    context: JsonDict = {}
    for role in ("topic_report", "knowledge_base"):
        item = _find_optional_input(inputs, role=role)
        if item is None:
            continue
        path_value = _as_str(item.get("path"), default="")
        if not path_value:
            continue
        resolved = _resolve_input_path(path_value)
        if not resolved.exists() or not resolved.is_file():
            continue
        _ensure_sha_if_present(item=item, path=resolved)
        if resolved.suffix.lower() == ".json":
            context[role] = _json_to_text(_load_json_file(resolved))
        else:
            context[role] = resolved.read_text(encoding="utf-8")[:8000]
    return context


def _json_to_text(data: JsonDict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if str(manifest.get("module_name", "")) != MODULE_NAME:
        raise NarrativePerspectiveFailure(
            code="NARR_MANIFEST_INVALID",
            tier="unrecoverable",
            message="Manifest module_name mismatch",
            details={"expected": MODULE_NAME},
        )
    params = _as_dict(manifest.get("params"))
    language = _as_str(params.get("language"), default="en")
    supported_languages = {"en", "zh"}
    if language not in supported_languages:
        raise NarrativePerspectiveFailure(
            code="NARR_LANGUAGE_UNSUPPORTED",
            tier="unrecoverable",
            message=f"Unsupported language '{language}', must be one of {sorted(supported_languages)}",
        )
    roles = {str(item.get("role", "")) for item in _as_inputs(manifest.get("inputs"))}
    required = {"scene_index", "media_metadata", "movie_outline"}
    if not required.issubset(roles):
        raise NarrativePerspectiveFailure(
            code="NARR_INPUT_MISSING",
            tier="unrecoverable",
            message="inputs must include scene_index, media_metadata, movie_outline",
        )


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists() or not path.is_file():
        raise NarrativePerspectiveFailure(
            code="NARR_MANIFEST_INVALID",
            tier="unrecoverable",
            message="Input manifest not found",
            details={"path": str(path)},
        )
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise NarrativePerspectiveFailure(
            code="NARR_MANIFEST_INVALID",
            tier="unrecoverable",
            message="Input manifest must be a JSON object",
        )
    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:
        raise NarrativePerspectiveFailure(
            code="NARR_MANIFEST_INVALID",
            tier="unrecoverable",
            message="Manifest schema validation failed",
            details={"validation_error": str(exc)},
        ) from exc
    return manifest


def _find_input(inputs: list[JsonDict], *, role: str) -> JsonDict:
    for item in inputs:
        if item.get("role") == role and isinstance(item.get("path"), str):
            return item
    raise NarrativePerspectiveFailure(
        code="NARR_INPUT_MISSING",
        tier="unrecoverable",
        message="Input role missing or invalid path",
        details={"role": role},
    )


def _find_optional_input(inputs: list[JsonDict], *, role: str) -> JsonDict | None:
    for item in inputs:
        if item.get("role") == role:
            return item
    return None


def _resolve_input_path(path_text: str) -> Path:
    path = Path(path_text).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (PROJECT_ROOT / path).resolve()


def _ensure_input_exists(*, path: Path, role: str) -> None:
    if not path.exists() or not path.is_file():
        raise NarrativePerspectiveFailure(
            code="NARR_INPUT_MISSING",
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
        raise NarrativePerspectiveFailure(
            code="NARR_INPUT_SHA_MISMATCH",
            tier="unrecoverable",
            message="Input sha256 mismatch",
            details={"path": str(path), "expected": expected, "actual": actual},
        )


def _clean_outputs(*, output_dir: Path, run_id: str) -> None:
    for name in (
        "narrative-constraints.json",
        "text-control-profile.json",
        "generation-log.json",
        "result.json",
    ):
        path = output_dir / name
        if path.exists():
            path.unlink()
    llm_dir = get_artifacts_dir(run_id) / "llm" / MODULE_NAME
    if llm_dir.exists() and llm_dir.is_dir():
        shutil.rmtree(llm_dir)


def _manifest_inputs_hash(manifest: JsonDict) -> str:
    encoded = json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    return f"sha256:{digest}"


def _build_success_result(
    *,
    manifest: JsonDict,
    run_id: str,
    attempt: int,
    inputs_hash: str,
    model_id: str,
    prompt_hash: str,
    output_schema_hash: str,
    outputs: list[JsonDict],
    metrics: JsonDict,
) -> JsonDict:
    return {
        "schema_version": "1.0",
        "ok": True,
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": str(manifest.get("run_id", run_id)),
        "attempt": attempt,
        "inputs_hash": inputs_hash,
        "outputs": outputs,
        "metrics": metrics,
        "provenance": {
            "tool_versions": {
                "model_id": model_id,
                "prompt_hash": prompt_hash,
                "output_schema_hash": output_schema_hash,
            },
            "contracts_version": str(manifest.get("schema_version", "1.0")),
            "hostname": _read_hostname(),
        },
        "error": None,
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
    return {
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


def _tier_to_exit_code(tier: str) -> int:
    if tier == "retryable":
        return EXIT_RETRYABLE
    if tier == "degradable":
        return EXIT_DEGRADED
    return EXIT_UNRECOVERABLE


def _write_json(path: Path, payload: JsonDict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")


def _load_json_file(path: Path) -> JsonDict:
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise NarrativePerspectiveFailure(
            code="NARR_MANIFEST_INVALID",
            tier="unrecoverable",
            message="JSON file must be object",
            details={"path": str(path)},
        )
    return cast(JsonDict, data)


def _read_hostname() -> str:
    try:
        import socket

        return socket.gethostname()
    except Exception:
        return "unknown"


def _sha256_prefixed(value: str) -> str:
    return "sha256:" + value


def _as_inputs(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    items: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            items.append(cast(JsonDict, item))
    return items


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


def _as_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in cast(list[object], value):
        if isinstance(item, str) and item.strip():
            result.append(item.strip())
    return result


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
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
