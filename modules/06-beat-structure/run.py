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


class _RecipeData(Protocol):
    recipe_id: str
    recipe_name: str
    recipe_description: str


class _ValidateResultData(Protocol):
    rule_checks: dict[str, object]
    overall_passed: bool
    needs_review: bool
    warnings: list[str]
    auto_corrections: int


class _BindingResultData(Protocol):
    valid_chapters: list[int]
    invalid_chapters: list[int]
    all_valid: bool
    coverage_pct: float
    covered_sequence_ids: frozenset[str]
    warnings: list[str]


class _ForeshadowResultData(Protocol):
    complete_pairs: list[JsonDict]
    orphaned_foreshadows: list[str]
    all_complete: bool
    warnings: list[str]


class _SchemaValidationError(Protocol):
    path: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_SchemaValidationError]: ...


class _SchemaValidatorFactory(Protocol):
    def __call__(self, schema: object) -> _SchemaValidator: ...


_recipes_module = importlib.import_module("lib.recipes")
_generator_module = importlib.import_module("lib.generator")
_validator_module = importlib.import_module("lib.validator")
_binder_module = importlib.import_module("lib.binder")

get_recipe = cast(
    Callable[..., tuple[_RecipeData, bool]],
    getattr(_recipes_module, "get_recipe"),
)
compute_section_budgets = cast(
    Callable[..., list[JsonDict]],
    getattr(_recipes_module, "compute_section_budgets"),
)
get_valid_sections = cast(
    Callable[..., frozenset[str]],
    getattr(_recipes_module, "get_valid_sections"),
)
render_prompt = cast(
    Callable[[Path, dict[str, object]], list[JsonDict]],
    getattr(_generator_module, "render_prompt"),
)
call_llm = cast(
    Callable[[Path, Path], JsonDict],
    getattr(_generator_module, "call_llm"),
)
parse_llm_output = cast(
    Callable[[str], JsonDict | None],
    getattr(_generator_module, "parse_llm_output"),
)
build_request_payload = cast(
    Callable[..., JsonDict],
    getattr(_generator_module, "build_request_payload"),
)
compute_cache_key = cast(
    Callable[..., str],
    getattr(_generator_module, "compute_cache_key"),
)
compute_params_hash = cast(
    Callable[[JsonDict], str],
    getattr(_generator_module, "compute_params_hash"),
)
validate_beat_sheet = cast(
    Callable[..., _ValidateResultData],
    getattr(_validator_module, "validate_beat_sheet"),
)
validate_bindings = cast(
    Callable[..., _BindingResultData],
    getattr(_binder_module, "validate_bindings"),
)
validate_foreshadow_pairs = cast(
    Callable[..., _ForeshadowResultData],
    getattr(_binder_module, "validate_foreshadow_pairs"),
)
repair_bindings = cast(
    Callable[..., list[JsonDict]],
    getattr(_binder_module, "repair_bindings"),
)
remove_orphaned_foreshadows = cast(
    Callable[..., None],
    getattr(_binder_module, "remove_orphaned_foreshadows"),
)
generate_fallback_beat_sheet = cast(
    Callable[..., JsonDict],
    getattr(_binder_module, "generate_fallback_beat_sheet"),
)
compress_durations = cast(
    Callable[..., None],
    getattr(_binder_module, "compress_durations"),
)

MODULE_NAME = "06-beat-structure"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_DEGRADED = 20
EXIT_UNRECOVERABLE = 30


class BeatStructureFailure(RuntimeError):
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
    except BeatStructureFailure as exc:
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
            code="BEAT_UNEXPECTED",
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

    target_duration_sec = _as_float(params.get("target_duration_sec"), default=420.0)
    base_words_per_sec = _as_float(params.get("words_per_sec"), default=2.5)
    language = _as_str(params.get("language"), default="en")
    temperature = _as_float(params.get("temperature"), default=0.7)
    max_tokens = _as_int(params.get("max_tokens"), default=4000)
    model_id = _as_str(params.get("model_id"), default="") or "default"
    max_retries = max(0, _as_int(params.get("max_retries"), default=2))

    narrative_constraints_item = _find_input(inputs, role="narrative_constraints")
    scene_index_item = _find_input(inputs, role="scene_index")
    media_metadata_item = _find_input(inputs, role="media_metadata")
    movie_outline_item = _find_input(inputs, role="movie_outline")
    text_control_profile_item = _find_optional_input(inputs, role="text_control_profile")

    narrative_constraints_path = _resolve_input_path(
        _as_str(narrative_constraints_item.get("path"), default="")
    )
    scene_index_path = _resolve_input_path(_as_str(scene_index_item.get("path"), default=""))
    media_metadata_path = _resolve_input_path(_as_str(media_metadata_item.get("path"), default=""))
    movie_outline_path = _resolve_input_path(_as_str(movie_outline_item.get("path"), default=""))
    text_control_profile_path: Path | None = None
    if text_control_profile_item is not None:
        path_text = _as_str(text_control_profile_item.get("path"), default="")
        if path_text:
            text_control_profile_path = _resolve_input_path(path_text)

    _ensure_input_exists(path=narrative_constraints_path, role="narrative_constraints")
    _ensure_input_exists(path=scene_index_path, role="scene_index")
    _ensure_input_exists(path=media_metadata_path, role="media_metadata")
    _ensure_input_exists(path=movie_outline_path, role="movie_outline")

    _ensure_sha_if_present(item=narrative_constraints_item, path=narrative_constraints_path)
    _ensure_sha_if_present(item=scene_index_item, path=scene_index_path)
    _ensure_sha_if_present(item=media_metadata_item, path=media_metadata_path)
    _ensure_sha_if_present(item=movie_outline_item, path=movie_outline_path)
    if text_control_profile_item is not None and text_control_profile_path is not None:
        _ensure_input_exists(path=text_control_profile_path, role="text_control_profile")
        _ensure_sha_if_present(item=text_control_profile_item, path=text_control_profile_path)

    try:
        narrative_data = _load_json_file(narrative_constraints_path)
    except BeatStructureFailure as exc:
        if exc.code == "BEAT_INVALID_MANIFEST":
            raise BeatStructureFailure(
                code="BEAT_NARRATIVE_CORRUPT",
                tier="unrecoverable",
                message="narrative_constraints is not a valid JSON object",
                details={"path": str(narrative_constraints_path)},
            ) from exc
        raise

    template_id = _as_str(narrative_data.get("template_id"), default="")
    central_claim = _as_str(narrative_data.get("claim"), default="").strip()
    beat_markers = _as_inputs(narrative_data.get("beat_markers"))
    beat_marker_types = _collect_beat_types(beat_markers)

    try:
        scene_index_data = _load_json_file(scene_index_path)
    except BeatStructureFailure as exc:
        if exc.code == "BEAT_INVALID_MANIFEST":
            raise BeatStructureFailure(
                code="BEAT_SCENE_INDEX_CORRUPT",
                tier="unrecoverable",
                message="scene_index is not a valid JSON object",
                details={"path": str(scene_index_path)},
            ) from exc
        raise

    sequences = _as_inputs(scene_index_data.get("sequences"))
    if len(sequences) == 0:
        raise BeatStructureFailure(
            code="BEAT_EMPTY_SEQUENCES",
            tier="unrecoverable",
            message="scene_index.sequences is empty",
            details={"path": str(scene_index_path)},
        )
    sequence_ids = _collect_sequence_ids(sequences)

    media_metadata: JsonDict = {}
    media_metadata_loaded = True
    try:
        media_metadata = _load_json_file(media_metadata_path)
    except BeatStructureFailure as exc:
        media_metadata_loaded = False
        logger.warning("media_metadata parse failed, use scene_index fallback: %s", exc)

    total_duration_sec = _extract_total_duration_sec(scene_index_data, media_metadata)
    if total_duration_sec <= 0.0:
        total_duration_sec = max(1.0, target_duration_sec)

    try:
        outline_text = movie_outline_path.read_text(encoding="utf-8").strip()
    except Exception as exc:
        raise BeatStructureFailure(
            code="BEAT_FILE_NOT_FOUND",
            tier="unrecoverable",
            message="Failed to read movie_outline",
            details={"path": str(movie_outline_path), "error": str(exc)},
        ) from exc
    if not outline_text:
        raise BeatStructureFailure(
            code="BEAT_EMPTY_OUTLINE",
            tier="unrecoverable",
            message="movie_outline is empty",
            details={"path": str(movie_outline_path)},
        )

    text_control_profile: JsonDict = {}
    if text_control_profile_path is not None:
        try:
            text_control_profile = _load_json_file(text_control_profile_path)
        except BeatStructureFailure:
            logger.warning("text_control_profile parse failed, skip optional context")
            text_control_profile = {}

    words_per_sec = _apply_text_control_profile_words_per_sec(
        base_words_per_sec=base_words_per_sec,
        text_control_profile=text_control_profile,
    )
    text_control_tempo = _as_str(text_control_profile.get("tempo"), default="")
    text_control_connector_list = _as_str_list(text_control_profile.get("connector_set"))
    text_control_connector_set = ", ".join(text_control_connector_list)

    recipe, needs_review_from_recipe = get_recipe(template_id=template_id)

    section_budgets = compute_section_budgets(
        recipe=recipe,
        target_duration_sec=target_duration_sec,
        words_per_sec=words_per_sec,
    )
    valid_sections = get_valid_sections(recipe=recipe)

    prompt_path = PROJECT_ROOT / "prompts" / MODULE_NAME / "prompt.md"
    output_schema_path = PROJECT_ROOT / "prompts" / MODULE_NAME / "output.schema.json"
    product_schema_path = PROJECT_ROOT / "contracts" / "beat-sheet.schema.json"

    try:
        output_schema_text = output_schema_path.read_text(encoding="utf-8")
    except Exception as exc:
        raise BeatStructureFailure(
            code="BEAT_PROMPT_RENDER_FAILED",
            tier="unrecoverable",
            message="Failed to read output.schema.json",
            details={"path": str(output_schema_path), "error": str(exc)},
        ) from exc

    sequences_summary = _build_sequences_summary(sequences)
    beat_markers_list = _build_beat_markers_list(beat_markers)
    section_budgets_table = _build_section_budgets_table(section_budgets)
    movie_title = _extract_movie_title(media_metadata)
    movie_duration_min = _extract_movie_duration_min(media_metadata)

    text_control_summary: JsonDict = {}
    if text_control_tempo or text_control_connector_set:
        text_control_summary = {
            "tempo": text_control_tempo,
            "connector_set": text_control_connector_set,
        }

    narrative_constraints_summary: JsonDict = {
        "template_id": template_id,
        "claim": central_claim,
        "beat_markers_list": beat_markers_list,
    }

    variables: JsonDict = {
        "movie_title": movie_title,
        "movie_duration_min": movie_duration_min,
        "movie_outline": outline_text,
        "narrative_constraints_template_id": template_id,
        "narrative_constraints_claim": central_claim,
        "beat_markers_list": beat_markers_list,
        "sequences_summary": sequences_summary,
        "structure_recipe": recipe.recipe_id,
        "recipe_description": recipe.recipe_description,
        "section_budgets": section_budgets,
        "section_budgets_table": section_budgets_table,
        "target_duration_sec": round(target_duration_sec, 3),
        "words_per_sec": round(words_per_sec, 3),
        "base_words_per_sec": round(base_words_per_sec, 3),
        "language": language,
        "beat_marker_types": beat_marker_types,
        "text_control_summary": text_control_summary,
        "text_control_tempo": text_control_tempo,
        "text_control_connector_set": text_control_connector_set,
        "output_schema": output_schema_text,
        "narrative_constraints_summary": narrative_constraints_summary,
    }

    try:
        rendered_messages = render_prompt(prompt_path, variables)
    except Exception as exc:
        raise BeatStructureFailure(
            code="BEAT_PROMPT_RENDER_FAILED",
            tier="unrecoverable",
            message="Failed to render prompt",
            details={"error": str(exc)},
        ) from exc

    prompt_serialized = json.dumps(
        rendered_messages,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    prompt_hash = _sha256_prefixed(hashlib.sha256(prompt_serialized.encode("utf-8")).hexdigest())
    output_schema_hash = _sha256_prefixed(file_sha256(output_schema_path))

    params_for_hash: JsonDict = {
        "target_duration_sec": target_duration_sec,
        "words_per_sec": words_per_sec,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "language": language,
    }
    params_hash = compute_params_hash(params_for_hash)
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
            target_duration_sec=target_duration_sec,
            sequence_ids=sequence_ids,
            logger=logger,
        )
        if resumed_result is not None:
            return resumed_result

    llm_calls = 0
    total_tokens_in = 0
    total_tokens_out = 0
    generation_logs: list[JsonDict] = []
    validation_result: _ValidateResultData | None = None
    parsed: JsonDict | None = None
    used_retry = 0

    for retry_index in range(max_retries + 1):
        used_retry = retry_index
        if retry_index == 0:
            attempt_dir = llm_root / "attempt_1"
        else:
            attempt_dir = llm_root / f"attempt_1_retry_{retry_index}"
        attempt_dir.mkdir(parents=True, exist_ok=True)

        request_payload = build_request_payload(
            model_id=model_id,
            messages=rendered_messages,
            temperature=temperature,
            max_tokens=max_tokens,
            prompt_hash=prompt_hash,
            output_schema_hash=output_schema_hash,
            variables=variables,
            params_hash=params_hash,
            inputs_hash=inputs_hash,
        )
        request_payload["cache_key"] = cache_key
        request_payload["retry"] = retry_index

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
            raise BeatStructureFailure(
                code="BEAT_LLM_CALL_FAILED",
                tier="retryable",
                message=f"LLM call failed (source: {llm_source})",
                details={"retry": retry_index, "error": str(exc)},
            ) from exc

        llm_calls += 1
        usage = _as_dict(response.get("usage"))
        total_tokens_in += _as_int(usage.get("input_tokens"), default=0)
        total_tokens_out += _as_int(usage.get("output_tokens"), default=0)

        raw_text = _as_str(response.get("raw_text"), default="")
        if not raw_text:
            raise BeatStructureFailure(
                code="BEAT_LLM_RESPONSE_INVALID",
                tier="retryable",
                message="response.raw_text is missing",
                details={"retry": retry_index},
            )
        _write_text(raw_path, raw_text)

        parsed = parse_llm_output(raw_text)
        if parsed is None:
            generation_logs.append(
                {
                    "retry": retry_index,
                    "dir": attempt_dir.name,
                    "parse_ok": False,
                    "schema_valid": False,
                    "validation_passed": False,
                }
            )
            if retry_index < max_retries:
                logger.info("LLM parse failed, retry=%s", retry_index + 1)
                continue
            break

        _write_json(parsed_path, parsed)

        schema_valid = _validate_product_schema(parsed, output_schema_path)
        validation_result = validate_beat_sheet(
            data=parsed,
            valid_sections=valid_sections,
            words_per_sec=words_per_sec,
            target_duration_sec=target_duration_sec,
        )

        validate_payload: JsonDict = {
            "schema_valid": schema_valid,
            "cache_key": cache_key,
            "rule_checks": _serialize_rule_checks(validation_result.rule_checks),
            "overall_passed": bool(schema_valid and validation_result.overall_passed),
            "needs_review": bool(validation_result.needs_review or not schema_valid),
            "warnings": validation_result.warnings,
            "auto_corrections": validation_result.auto_corrections,
            "usage": usage,
        }
        _write_json(validate_path, validate_payload)

        generation_logs.append(
            {
                "retry": retry_index,
                "dir": attempt_dir.name,
                "parse_ok": True,
                "schema_valid": schema_valid,
                "validation_passed": bool(validation_result.overall_passed),
                "overall_passed": bool(schema_valid and validation_result.overall_passed),
                "warnings": validation_result.warnings,
                "auto_corrections": validation_result.auto_corrections,
            }
        )

        if schema_valid and validation_result.overall_passed:
            break

        if retry_index < max_retries:
            # TODO(Jimi): Retry feedback injection is simplified; append structured failure reasons later.
            logger.info("Validation failed, retry=%s", retry_index + 1)
            continue

    needs_review = bool(needs_review_from_recipe)

    if parsed is None:
        parsed = {}

    llm_validation_passed = (
        validation_result is not None
        and validation_result.overall_passed
        and _validate_product_schema(parsed, output_schema_path)
    )

    if not llm_validation_passed:
        fallback = generate_fallback_beat_sheet(
            section_budgets=section_budgets,
            sequences=sequences,
            words_per_sec=words_per_sec,
            target_duration_sec=target_duration_sec,
        )
        parsed = fallback
        needs_review = True
        generation_logs.append(
            {
                "event": "fallback_generated",
                "reason": "llm_validation_failed",
            }
        )

    chapters = _as_inputs(parsed.get("chapters"))
    if len(chapters) == 0:
        fallback = generate_fallback_beat_sheet(
            section_budgets=section_budgets,
            sequences=sequences,
            words_per_sec=words_per_sec,
            target_duration_sec=target_duration_sec,
        )
        chapters = _as_inputs(fallback.get("chapters"))
        parsed["foreshadow_payoff_pairs"] = []
        needs_review = True

    _sequences_by_id: dict[str, JsonDict] = {}
    for seq in sequences:
        sid = _as_str(seq.get("id"), default="")
        if sid:
            _sequences_by_id[sid] = seq

    placeholder_segment_goals = 0

    for index, chapter in enumerate(chapters):
        chapter_id = _as_str(chapter.get("chapter_id"), default=f"ch_{index + 1:03d}")
        chapter_label = _as_str(chapter.get("chapter_label"), default="").strip() or chapter_id
        section = _as_str(chapter.get("section"), default="").strip()
        if not section:
            if index < len(section_budgets):
                section = _as_str(section_budgets[index].get("section_name"), default="setup")
            else:
                section = "setup"
        if section not in valid_sections:
            # TODO(Jimi): Unknown section fallback is simplified; map by semantic section affinity later.
            section = next(iter(valid_sections), "setup")
            needs_review = True

        duration = max(0.1, _as_float(chapter.get("target_duration_sec"), default=0.0))
        target_words = round(duration * words_per_sec)
        sequence_id_range = _as_str_list(chapter.get("sequence_id_range"))
        segment_goal = _as_str(chapter.get("segment_goal"), default="").strip()
        if len(segment_goal) < 15:
            segment_goal = _derive_segment_goal_from_sequences(
                section=section,
                sequence_id_range=sequence_id_range,
                sequences_by_id=_sequences_by_id,
            )
            if segment_goal.startswith("[fallback]"):
                needs_review = True

        time_range_value = chapter.get("time_range")
        time_range: JsonDict | None = None
        if isinstance(time_range_value, dict):
            time_range_dict = _as_dict(cast(object, time_range_value))
            start_sec = _as_float(time_range_dict.get("start"), default=0.0)
            end_sec = _as_float(time_range_dict.get("end"), default=0.0)
            if end_sec > start_sec:
                time_range = {"start": start_sec, "end": end_sec}

        beat_marker_refs = _as_str_list(chapter.get("beat_marker_refs"))
        if len(beat_marker_refs) == 0:
            beat_marker_refs = ["escalation"]
            if section in {"hook"}:
                beat_marker_refs = ["hook"]
            if section in {"reveal"}:
                beat_marker_refs = ["reveal"]
            if section in {"closing", "resolution", "aftermath"}:
                beat_marker_refs = ["close"]

        chapter_tags = _as_str_list(chapter.get("chapter_tags"))
        if len(chapter_tags) == 0:
            chapter_tags = [section]
        if chapter_tags[0].strip().lower() != section:
            chapter_tags = [section] + chapter_tags

        emotion_arc = _as_str(chapter.get("emotion_arc"), default="").strip()
        if emotion_arc not in {"tension", "humor", "sadness", "calm", "climax", "awe"}:
            emotion_arc = "tension"

        foreshadow_payoff = chapter.get("foreshadow_payoff")
        if not isinstance(foreshadow_payoff, dict):
            foreshadow_payoff = None

        chapter["chapter_id"] = chapter_id
        chapter["chapter_label"] = chapter_label
        chapter["section"] = section
        chapter["target_duration_sec"] = duration
        chapter["target_words"] = target_words
        chapter["segment_goal"] = segment_goal
        if segment_goal.startswith("[fallback]") or segment_goal.startswith("[auto-generated]"):
            placeholder_segment_goals += 1
        chapter["sequence_id_range"] = sequence_id_range
        chapter["time_range"] = time_range
        chapter["beat_marker_refs"] = beat_marker_refs
        chapter["foreshadow_payoff"] = foreshadow_payoff
        chapter["chapter_tags"] = chapter_tags
        chapter["emotion_arc"] = emotion_arc

    binding = validate_bindings(
        chapters=chapters,
        sequence_ids=sequence_ids,
        total_duration_sec=total_duration_sec,
    )
    if not binding.all_valid:
        repaired = repair_bindings(
            chapters=chapters,
            sequences=sequences,
            total_duration_sec=total_duration_sec,
        )
        chapters = repaired
        parsed["chapters"] = chapters
        needs_review = True
        generation_logs.append(
            {
                "event": "binding_repaired",
                "invalid_chapters": binding.invalid_chapters,
                "warnings": binding.warnings,
            }
        )
        binding = validate_bindings(
            chapters=chapters,
            sequence_ids=sequence_ids,
            total_duration_sec=total_duration_sec,
        )

    foreshadow_result = validate_foreshadow_pairs(chapters=chapters)
    if not foreshadow_result.all_complete:
        remove_orphaned_foreshadows(
            chapters=chapters,
            orphaned_pair_ids=foreshadow_result.orphaned_foreshadows,
        )
        needs_review = True
        generation_logs.append(
            {
                "event": "foreshadow_repaired",
                "orphaned_pair_ids": foreshadow_result.orphaned_foreshadows,
                "warnings": foreshadow_result.warnings,
            }
        )
        foreshadow_result = validate_foreshadow_pairs(chapters=chapters)

    parsed["foreshadow_payoff_pairs"] = foreshadow_result.complete_pairs

    actual_duration_before = sum(
        _as_float(ch.get("target_duration_sec"), default=0.0) for ch in chapters
    )
    duration_deviation_ratio_before = (
        abs(actual_duration_before - target_duration_sec) / target_duration_sec
        if target_duration_sec > 0
        else 0.0
    )

    compressible_sections = frozenset(
        {
            "escalation",
            "setup",
            "confrontation",
            "clues",
            "misdirection",
            "closing",
            "resolution",
        }
    )
    protected_sections = frozenset({"hook", "reveal", "aftermath"})

    if duration_deviation_ratio_before > 0.20:
        compress_durations(
            chapters=chapters,
            target_duration_sec=target_duration_sec,
            words_per_sec=words_per_sec,
            compressible_sections=compressible_sections,
            protected_sections=protected_sections,
        )
        needs_review = True
        generation_logs.append(
            {
                "event": "duration_compressed",
                "deviation_before_pct": round(duration_deviation_ratio_before * 100.0, 3),
            }
        )

    for chapter in chapters:
        duration = max(0.1, _as_float(chapter.get("target_duration_sec"), default=0.0))
        chapter["target_duration_sec"] = duration
        chapter["target_words"] = round(duration * words_per_sec)

    total_chapters = len(chapters)
    if total_chapters < 3:
        raise BeatStructureFailure(
            code="BEAT_DURATION_DEGRADATION_FAILED",
            tier="degradable",
            message="degraded beat sheet still has fewer than 3 chapters",
            details={"total_chapters": total_chapters},
        )

    actual_duration_sec = sum(
        _as_float(ch.get("target_duration_sec"), default=0.0) for ch in chapters
    )
    duration_deviation_pct = (
        round(abs(actual_duration_sec - target_duration_sec) / target_duration_sec * 100.0, 3)
        if target_duration_sec > 0
        else 0.0
    )
    total_words = sum(_as_int(ch.get("target_words"), default=0) for ch in chapters)

    beat_sheet: JsonDict = {
        "schema_version": "1.0",
        "target_duration_sec": round(target_duration_sec, 3),
        "actual_duration_sec": round(actual_duration_sec, 3),
        "duration_deviation_pct": duration_deviation_pct,
        "total_chapters": total_chapters,
        "total_words": total_words,
        "words_per_sec": round(words_per_sec, 3),
        "structure_recipe": recipe.recipe_id,
        "chapters": chapters,
        "foreshadow_payoff_pairs": foreshadow_result.complete_pairs,
        "needs_review": bool(needs_review),
        "generation_metadata": {
            "model_id": model_id,
            "prompt_hash": prompt_hash,
            "output_schema_hash": output_schema_hash,
            "params_hash": params_hash,
        },
    }

    product_schema_ok = _validate_product_schema(beat_sheet, product_schema_path)
    if not product_schema_ok:
        beat_sheet["needs_review"] = True
        needs_review = True

    beat_sheet_path = output_dir / "beat-sheet.json"
    generation_log_path = output_dir / "generation-log.json"

    generation_log_payload: JsonDict = {
        "attempts": generation_logs,
        "llm_calls": llm_calls,
        "total_tokens_in": total_tokens_in,
        "total_tokens_out": total_tokens_out,
        "retries": used_retry,
        "validation_passed": bool(llm_validation_passed),
        "binding_passed": bool(binding.all_valid),
        "binding_warnings": binding.warnings,
        "sequence_coverage_pct": round(binding.coverage_pct, 3),
        "foreshadow_complete": bool(foreshadow_result.all_complete),
        "foreshadow_warnings": foreshadow_result.warnings,
        "product_schema_ok": product_schema_ok,
        "needs_review": bool(needs_review),
        "media_metadata_loaded": media_metadata_loaded,
        "cache_key": cache_key,
    }

    _write_json(beat_sheet_path, beat_sheet)
    _write_json(generation_log_path, generation_log_payload)
    _write_text(cache_key_file, cache_key + "\n")

    beat_sheet_sha = file_sha256(beat_sheet_path)
    generation_log_sha = file_sha256(generation_log_path)

    covered_sequences = len(binding.covered_sequence_ids)
    total_sequences = len(sequence_ids)

    return _build_success_result(
        manifest=manifest,
        run_id=run_id,
        attempt=attempt,
        inputs_hash=inputs_hash,
        model_id=model_id,
        prompt_hash=prompt_hash,
        output_schema_hash=output_schema_hash,
        outputs=[
            {"role": "beat_sheet", "path": "beat-sheet.json", "sha256": beat_sheet_sha},
            {
                "role": "generation_log",
                "path": "generation-log.json",
                "sha256": generation_log_sha,
            },
        ],
        metrics={
            "total_chapters": total_chapters,
            "total_words": total_words,
            "actual_duration_sec": round(actual_duration_sec, 3),
            "target_duration_sec": round(target_duration_sec, 3),
            "duration_deviation_pct": duration_deviation_pct,
            "structure_recipe": recipe.recipe_id,
            "text_control_tempo": text_control_tempo,
            "words_per_sec": round(words_per_sec, 3),
            "foreshadow_payoff_pairs_count": len(foreshadow_result.complete_pairs),
            "sequences_covered": covered_sequences,
            "sequences_total": total_sequences,
            "segment_goal_placeholder_ratio": round(
                placeholder_segment_goals / max(1, total_chapters), 3
            ),
            "needs_review": bool(needs_review),
            "retries": used_retry,
            "total_llm_calls": llm_calls,
            "total_llm_tokens_in": total_tokens_in,
            "total_llm_tokens_out": total_tokens_out,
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
    target_duration_sec: float,
    sequence_ids: frozenset[str],
    logger: logging.Logger,
) -> JsonDict | None:
    beat_sheet_path = output_dir / "beat-sheet.json"
    generation_log_path = output_dir / "generation-log.json"
    if (
        not beat_sheet_path.exists()
        or not generation_log_path.exists()
        or not cache_key_file.exists()
    ):
        return None

    cached_key = cache_key_file.read_text(encoding="utf-8").strip()
    if cached_key != cache_key:
        return None

    beat_sheet = _load_json_file(beat_sheet_path)
    total_chapters = _as_int(beat_sheet.get("total_chapters"), default=0)
    total_words = _as_int(beat_sheet.get("total_words"), default=0)
    actual_duration_sec = _as_float(beat_sheet.get("actual_duration_sec"), default=0.0)
    duration_deviation_pct = _as_float(beat_sheet.get("duration_deviation_pct"), default=0.0)
    structure_recipe = _as_str(beat_sheet.get("structure_recipe"), default="")
    needs_review = bool(beat_sheet.get("needs_review", False))
    foreshadow_payoff_pairs = _as_inputs(beat_sheet.get("foreshadow_payoff_pairs"))

    chapters = _as_inputs(beat_sheet.get("chapters"))
    resume_placeholder_count = 0
    for ch in chapters:
        sg = _as_str(ch.get("segment_goal"), default="")
        if sg.startswith("[fallback]") or sg.startswith("[auto-generated]"):
            resume_placeholder_count += 1
    resume_placeholder_ratio = round(resume_placeholder_count / max(1, total_chapters), 3)

    logger.info("Resume hit: cache key matched, skip LLM")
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
                "role": "beat_sheet",
                "path": "beat-sheet.json",
                "sha256": file_sha256(beat_sheet_path),
            },
            {
                "role": "generation_log",
                "path": "generation-log.json",
                "sha256": file_sha256(generation_log_path),
            },
        ],
        metrics={
            "total_chapters": total_chapters,
            "total_words": total_words,
            "actual_duration_sec": round(actual_duration_sec, 3),
            "target_duration_sec": round(target_duration_sec, 3),
            "duration_deviation_pct": round(duration_deviation_pct, 3),
            "structure_recipe": structure_recipe,
            "foreshadow_payoff_pairs_count": len(foreshadow_payoff_pairs),
            "sequences_covered": 0,
            "sequences_total": len(sequence_ids),
            "segment_goal_placeholder_ratio": resume_placeholder_ratio,
            "needs_review": needs_review,
            "retries": 0,
            "total_llm_calls": 0,
            "total_llm_tokens_in": 0,
            "total_llm_tokens_out": 0,
        },
    )


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if str(manifest.get("module_name", "")) != MODULE_NAME:
        raise BeatStructureFailure(
            code="BEAT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest module_name mismatch",
            details={"expected": MODULE_NAME},
        )

    params = _as_dict(manifest.get("params"))
    target_duration_sec = _as_float(params.get("target_duration_sec"), default=420.0)
    if target_duration_sec < 180.0 or target_duration_sec > 600.0:
        raise BeatStructureFailure(
            code="BEAT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="params.target_duration_sec must be in [180, 600]",
            details={"target_duration_sec": target_duration_sec},
        )

    language = _as_str(params.get("language"), default="en")
    supported_languages = {"en", "zh"}
    if language not in supported_languages:
        raise BeatStructureFailure(
            code="BEAT_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Unsupported language '{language}', must be one of {sorted(supported_languages)}",
            details={"language": language},
        )

    roles = {str(item.get("role", "")) for item in _as_inputs(manifest.get("inputs"))}
    required_roles = {
        "narrative_constraints",
        "scene_index",
        "media_metadata",
        "movie_outline",
    }
    if not required_roles.issubset(roles):
        raise BeatStructureFailure(
            code="BEAT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="inputs missing required roles",
            details={"required": sorted(required_roles), "actual": sorted(roles)},
        )


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists() or not path.is_file():
        raise BeatStructureFailure(
            code="BEAT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input manifest not found",
            details={"path": str(path)},
        )
    try:
        with path.open("r", encoding="utf-8") as f:
            data = cast(object, json.load(f))
    except Exception as exc:
        raise BeatStructureFailure(
            code="BEAT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input manifest is not valid JSON",
            details={"path": str(path), "error": str(exc)},
        ) from exc

    if not isinstance(data, dict):
        raise BeatStructureFailure(
            code="BEAT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input manifest must be a JSON object",
            details={"path": str(path)},
        )

    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:
        raise BeatStructureFailure(
            code="BEAT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest schema validation failed",
            details={"validation_error": str(exc)},
        ) from exc
    return manifest


def _find_input(inputs: list[JsonDict], *, role: str) -> JsonDict:
    for item in inputs:
        if item.get("role") == role and isinstance(item.get("path"), str):
            return item
    raise BeatStructureFailure(
        code="BEAT_INVALID_MANIFEST",
        tier="unrecoverable",
        message="Input role missing or path invalid",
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
        raise BeatStructureFailure(
            code="BEAT_FILE_NOT_FOUND",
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
        raise BeatStructureFailure(
            code="BEAT_SHA256_MISMATCH",
            tier="unrecoverable",
            message="Input sha256 mismatch",
            details={"path": str(path), "expected": expected, "actual": actual},
        )


def _clean_outputs(*, output_dir: Path, run_id: str) -> None:
    for name in ("beat-sheet.json", "generation-log.json", "result.json"):
        target = output_dir / name
        if target.exists() and target.is_file():
            target.unlink()
    llm_root = get_artifacts_dir(run_id) / "llm" / MODULE_NAME
    if llm_root.exists() and llm_root.is_dir():
        shutil.rmtree(llm_root)


def _manifest_inputs_hash(manifest: JsonDict) -> str:
    inputs = _as_inputs(manifest.get("inputs"))
    pieces: list[str] = []
    for role in (
        "narrative_constraints",
        "scene_index",
        "media_metadata",
        "movie_outline",
        "text_control_profile",
    ):
        item = _find_optional_input(inputs, role=role)
        if item is None:
            pieces.append(f"{role}:")
            continue
        sha = _as_str(item.get("sha256"), default="")
        path = _as_str(item.get("path"), default="")
        pieces.append(f"{role}:{sha or path}")
    raw = "|".join(pieces)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return "sha256:" + digest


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
    try:
        with path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            _ = f.write("\n")
    except Exception as exc:
        raise BeatStructureFailure(
            code="BEAT_WRITE_FAILED",
            tier="unrecoverable",
            message="Failed to write JSON artifact",
            details={"path": str(path), "error": str(exc)},
        ) from exc


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _ = path.write_text(text, encoding="utf-8")
    except Exception as exc:
        raise BeatStructureFailure(
            code="BEAT_WRITE_FAILED",
            tier="unrecoverable",
            message="Failed to write text artifact",
            details={"path": str(path), "error": str(exc)},
        ) from exc


def _load_json_file(path: Path) -> JsonDict:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = cast(object, json.load(f))
    except Exception as exc:
        raise BeatStructureFailure(
            code="BEAT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Invalid JSON file",
            details={"path": str(path), "error": str(exc)},
        ) from exc
    if not isinstance(data, dict):
        raise BeatStructureFailure(
            code="BEAT_INVALID_MANIFEST",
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


def _build_sequences_summary(sequences: list[JsonDict]) -> str:
    lines: list[str] = []
    for seq in sequences:
        seq_id = _as_str(seq.get("id"), default="unknown_sequence")
        start_sec = _as_float(seq.get("start_sec"), default=0.0)
        end_sec = _as_float(seq.get("end_sec"), default=0.0)
        dialogue_summary = _as_str(seq.get("dialogue_summary"), default="").strip()
        line = f"- {seq_id}: {round(start_sec, 2)} -> {round(end_sec, 2)}"
        if dialogue_summary:
            line += " | " + dialogue_summary[:160]
        lines.append(line)
    return "\n".join(lines)


def _build_beat_markers_list(beat_markers: list[JsonDict]) -> str:
    if len(beat_markers) == 0:
        return "- (none)"
    lines: list[str] = []
    for marker in beat_markers:
        beat_type = _as_str(marker.get("beat_type"), default="unknown")
        sequence_id = _as_str(marker.get("sequence_id"), default="")
        intent = _as_str(marker.get("intent"), default="").strip()
        emotion_tag = _as_str(marker.get("emotion_tag"), default="").strip()
        time_range = marker.get("time_range")
        time_text = ""
        if isinstance(time_range, dict):
            time_range_dict = _as_dict(cast(object, time_range))
            start = _as_float(time_range_dict.get("start"), default=0.0)
            end = _as_float(time_range_dict.get("end"), default=0.0)
            if end > start:
                time_text = f" [{round(start, 2)}->{round(end, 2)}]"
        suffix_parts: list[str] = []
        if sequence_id:
            suffix_parts.append(sequence_id)
        if intent:
            suffix_parts.append(intent[:120])
        if emotion_tag:
            suffix_parts.append("emotion=" + emotion_tag)
        suffix_text = " | ".join(suffix_parts)
        if suffix_text:
            lines.append(f"- {beat_type}{time_text} | {suffix_text}")
        else:
            lines.append(f"- {beat_type}{time_text}")
    return "\n".join(lines)


def _build_section_budgets_table(section_budgets: list[JsonDict]) -> str:
    rows: list[str] = []
    for budget in section_budgets:
        section_name = _as_str(budget.get("section_name"), default="unknown")
        duration = round(_as_float(budget.get("target_duration_sec"), default=0.0), 2)
        words = _as_int(budget.get("target_words"), default=0)
        ratio = round(_as_float(budget.get("ratio"), default=0.0), 4)
        rows.append(f"| {section_name} | {duration} | {words} | {ratio} |")
    return "\n".join(rows)


def _extract_total_duration_sec(scene_index_data: JsonDict, media_metadata: JsonDict) -> float:
    proxy_duration_sec = _as_float(scene_index_data.get("proxy_duration_sec"), default=0.0)
    if proxy_duration_sec > 0.0:
        return proxy_duration_sec

    sequences = _as_inputs(scene_index_data.get("sequences"))
    max_end_sec = 0.0
    for seq in sequences:
        end_sec = _as_float(seq.get("end_sec"), default=0.0)
        if end_sec > max_end_sec:
            max_end_sec = end_sec
    if max_end_sec > 0.0:
        return max_end_sec

    source = _as_dict(media_metadata.get("source"))
    source_duration_sec = _as_float(source.get("duration_sec"), default=0.0)
    return max(0.0, source_duration_sec)


def _extract_movie_title(media_metadata: JsonDict) -> str:
    format_node = _as_dict(media_metadata.get("format"))
    tags = _as_dict(format_node.get("tags"))
    title = _as_str(tags.get("title"), default="").strip()
    if title:
        return title

    source = _as_dict(media_metadata.get("source"))
    source_path = _as_str(source.get("path"), default="").strip()
    if source_path:
        return Path(source_path).stem

    return "Unknown Title"


def _extract_movie_duration_min(media_metadata: JsonDict) -> str:
    source = _as_dict(media_metadata.get("source"))
    duration_sec = _as_float(source.get("duration_sec"), default=0.0)
    if duration_sec <= 0.0:
        return ""
    return str(round(duration_sec / 60.0, 2))


def _apply_text_control_profile_words_per_sec(
    *, base_words_per_sec: float, text_control_profile: JsonDict
) -> float:
    tempo = _as_str(text_control_profile.get("tempo"), default="")
    multiplier_map = {
        "fast_short": 1.08,
        "medium_mixed": 1.02,
        "medium_steady": 1.0,
        "slow_deliberate": 0.9,
    }
    multiplier = multiplier_map.get(tempo, 1.0)
    effective = max(1.5, min(4.0, base_words_per_sec * multiplier))
    return round(effective, 3)


def _collect_sequence_ids(sequences: list[JsonDict]) -> frozenset[str]:
    values: set[str] = set()
    for seq in sequences:
        seq_id = _as_str(seq.get("id"), default="").strip()
        if seq_id:
            values.add(seq_id)
    return frozenset(values)


def _derive_segment_goal_from_sequences(
    *,
    section: str,
    sequence_id_range: list[str],
    sequences_by_id: dict[str, JsonDict],
) -> str:
    if not sequence_id_range:
        return f"[fallback] {section} segment — no sequences assigned"

    summaries: list[str] = []
    functions: list[str] = []
    all_characters: list[str] = []

    for sid in sequence_id_range:
        seq = sequences_by_id.get(sid)
        if seq is None:
            continue
        s = _as_str(seq.get("summary"), default="").strip()
        if s:
            summaries.append(s)
        narrative_function = _as_str(seq.get("narrative_function"), default="").strip()
        if narrative_function:
            functions.append(narrative_function)
        chars_value = seq.get("characters")
        if isinstance(chars_value, list):
            for character in chars_value:
                if (
                    isinstance(character, str)
                    and character.strip()
                    and character.strip() not in all_characters
                ):
                    all_characters.append(character.strip())

    if not summaries and not functions:
        return f"[fallback] {section} segment covering sequences {', '.join(sequence_id_range[:3])}"

    combined_summary = "; ".join(summaries[:3])
    if len(combined_summary) > 200:
        combined_summary = combined_summary[:197] + "..."

    unique_functions: list[str] = []
    for function in functions:
        if function not in unique_functions:
            unique_functions.append(function)

    parts: list[str] = [f"{section}:"]
    if combined_summary:
        parts.append(combined_summary)
    if unique_functions:
        parts.append(f"(function: {', '.join(unique_functions[:2])})")
    if all_characters:
        parts.append(f"(featuring {', '.join(all_characters[:4])})")

    return " ".join(parts)


def _collect_beat_types(beat_markers: list[JsonDict]) -> str:
    values: set[str] = set()
    for marker in beat_markers:
        beat_type = _as_str(marker.get("beat_type"), default="").strip()
        if beat_type:
            values.add(beat_type)
    if len(values) == 0:
        return "hook, escalation, climax, reveal, payoff, close"
    return ", ".join(sorted(values))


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


def _serialize_rule_checks(checks: dict[str, object]) -> JsonDict:
    payload: JsonDict = {}
    for key, item in checks.items():
        if isinstance(item, dict):
            check = _as_dict(cast(object, item))
            payload[key] = {
                "passed": bool(check.get("passed", False)),
                "reason": check.get("reason"),
            }
            continue
        passed = bool(getattr(item, "passed", False))
        reason = getattr(item, "reason", None)
        payload[key] = {"passed": passed, "reason": reason}
    return payload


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


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default


def _as_int(value: object, *, default: int) -> int:
    if isinstance(value, bool):
        return default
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


def _as_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in cast(list[object], value):
        if isinstance(item, str) and item.strip():
            items.append(item.strip())
    return items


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
