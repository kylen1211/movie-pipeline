from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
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


class _GenerationParamsData(Protocol):
    target_words: int
    segment_count: int
    segment_plan: list[JsonDict]


class _QcResultData(Protocol):
    schema_valid: bool
    qc_checks: JsonDict
    overall_passed: bool
    needs_review: bool
    cliche_matches: list[str]


class _ConsistencyResultData(Protocol):
    character_names: dict[str, int]
    duplicate_sentences: list[JsonDict]
    unsupported_entities_count: int
    total_words_deviation_pct: float
    all_segments_passed: bool


class _RunConsistencyCheck(Protocol):
    def __call__(
        self,
        segments: list[JsonDict],
        target_words: int,
        *,
        outline_text: str = "",
        language: str = "en",
    ) -> _ConsistencyResultData: ...


class _SchemaValidationError(Protocol):
    path: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_SchemaValidationError]: ...


class _SchemaValidatorFactory(Protocol):
    def __call__(self, schema: object) -> _SchemaValidator: ...


_planner_module = importlib.import_module("lib.planner")
_generator_module = importlib.import_module("lib.generator")
_qc_module = importlib.import_module("lib.qc")

compute_generation_params = cast(
    Callable[[JsonDict, object | None], _GenerationParamsData],
    getattr(_planner_module, "compute_generation_params"),
)
compute_params_hash = cast(
    Callable[[JsonDict, list[JsonDict]], str], getattr(_planner_module, "compute_params_hash")
)
build_previous_summary = cast(
    Callable[[list[JsonDict]], str], getattr(_planner_module, "build_previous_summary")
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

check_segment = cast(Callable[..., _QcResultData], getattr(_qc_module, "check_segment"))
run_consistency_check = cast(_RunConsistencyCheck, getattr(_qc_module, "run_consistency_check"))
count_text_units = cast(Callable[[str, str], int], getattr(_qc_module, "count_text_units"))

LANGUAGE_FULL_NAMES: dict[str, str] = {"en": "English", "zh": "Chinese"}

MODULE_NAME = "08-scriptwriting"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_DEGRADED = 20
EXIT_UNRECOVERABLE = 30


class ScriptwritingFailure(RuntimeError):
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
            manifest=manifest, output_dir=output_dir, run_id=run_id, resume=resume, logger=logger
        )
        processing_time = time.perf_counter() - start_ts
        result["processing_time_sec"] = round(processing_time, 3)
        _ = write_result(output_dir, result)
        logger.info("%s completed", MODULE_NAME)
        return EXIT_SUCCESS
    except ScriptwritingFailure as exc:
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
            code="SCRIPT_UNEXPECTED",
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

    metadata_item = _find_input(inputs, role="media_metadata")
    outline_item = _find_input(inputs, role="movie_outline")
    metadata_path = _resolve_input_path(cast(str, metadata_item["path"]))
    outline_path = _resolve_input_path(cast(str, outline_item["path"]))

    _ensure_input_exists(path=metadata_path, role="media_metadata")
    _ensure_input_exists(path=outline_path, role="movie_outline")
    _ensure_sha_if_present(item=metadata_item, path=metadata_path)
    _ensure_sha_if_present(item=outline_item, path=outline_path)

    optional_context = _load_optional_inputs(inputs=inputs)
    metadata = _load_json_file(metadata_path)
    outline_text = outline_path.read_text(encoding="utf-8").strip()
    if not outline_text:
        raise ScriptwritingFailure(
            code="SCRIPT_EMPTY_OUTLINE",
            tier="unrecoverable",
            message="Outline file is empty",
            details={"path": str(outline_path)},
        )

    movie_title = _extract_movie_title(metadata, metadata_path)
    movie_duration_min = _extract_movie_duration_min(metadata)
    movie_genre = _extract_movie_genre(metadata)
    beat_sheet = optional_context.get("beat_sheet")
    beat_sheet_summary = _summarize_beat_sheet(beat_sheet)
    narrative_constraints_summary = _summarize_narrative_constraints(
        optional_context.get("narrative_constraints")
    )
    text_control_summary = _summarize_text_control_profile(
        optional_context.get("text_control_profile")
    )
    compression_ratio = _compute_compression_ratio(
        target_duration_min=_as_float(params.get("target_duration_min"), default=8.0),
        metadata=metadata,
    )
    compression_ratio_ok = _compression_ratio_within_profile(
        compression_ratio=compression_ratio,
        content_profile=optional_context.get("content_profile"),
    )
    content_profile_type = _extract_content_profile_type(optional_context.get("content_profile"))
    sequence_index_data = optional_context.get("sequence_index")
    sequence_index_summary = _summarize_sequence_index(sequence_index_data)
    language = _as_str(params.get("language"), default="en")

    effective_text_controls = _derive_effective_text_controls(
        params=params,
        text_control_profile=optional_context.get("text_control_profile"),
        language=language,
    )
    effective_params = dict(params)
    effective_params["target_wpm"] = effective_text_controls["target_wpm"]
    effective_params["max_sentence_words"] = effective_text_controls["max_sentence_words"]

    generation_params = compute_generation_params(effective_params, beat_sheet)
    params_hash = compute_params_hash(effective_params, generation_params.segment_plan)

    prompt_path = PROJECT_ROOT / "prompts" / MODULE_NAME / "prompt.md"
    content_type_guidelines = _load_content_type_template(content_profile_type, logger)
    output_schema_path = PROJECT_ROOT / "prompts" / MODULE_NAME / "output.schema.json"
    product_schema_path = PROJECT_ROOT / "contracts" / "script-segments.schema.json"
    prompt_hash = _sha256_prefixed(file_sha256(prompt_path))
    output_schema_hash = _sha256_prefixed(file_sha256(output_schema_path))
    output_schema_text = output_schema_path.read_text(encoding="utf-8")

    llm_root = get_artifacts_dir(run_id) / "llm" / MODULE_NAME
    llm_root.mkdir(parents=True, exist_ok=True)

    completed_segments: list[JsonDict] = []
    generation_log: list[JsonDict] = []
    resumed = _load_resumed_segments(llm_root=llm_root) if resume else {}

    model_id_value = _as_str(params.get("model_id"), default="") or "default"
    max_retries = _as_int(params.get("max_retries_per_segment"), default=2)
    language_full_name = LANGUAGE_FULL_NAMES.get(language, "English")
    max_sentence_words = cast(int, effective_text_controls["max_sentence_words"])
    temperature = _as_float(params.get("temperature"), default=0.7)
    max_tokens = _as_int(params.get("max_tokens"), default=2000)
    tone = _as_str(params.get("tone"), default="engaging_informative")
    target_wpm = cast(int, effective_text_controls["target_wpm"])
    cliche_blacklist = _as_str_list(params.get("cliche_blacklist"))
    if not cliche_blacklist:
        cliche_blacklist = [
            "as we all know",
            "needless to say",
            "it goes without saying",
            "without further ado",
        ]

    parse_success_segments = 0
    llm_calls = 0
    total_tokens_in = 0
    total_tokens_out = 0
    segments_retried = 0

    for plan in generation_params.segment_plan:
        seg_index = _as_int(plan.get("index"), default=0)
        seg_dir_name = f"seg_{seg_index:03d}"

        resumed_segment = resumed.get(seg_dir_name)
        if resumed_segment is not None:
            completed_segments.append(resumed_segment)
            generation_log.append(
                {
                    "segment_id": resumed_segment["id"],
                    "index": seg_index,
                    "resumed": True,
                    "attempts": 0,
                    "passed": True,
                    "needs_review": False,
                }
            )
            parse_success_segments += 1
            logger.info("Resume hit: skip segment %s", seg_dir_name)
            continue

        previous_summary = build_previous_summary(completed_segments)
        segment_result, segment_log, segment_calls, seg_in, seg_out, parse_ok = (
            _generate_single_segment(
                llm_root=llm_root,
                plan=plan,
                total_segments=generation_params.segment_count,
                movie_title=movie_title,
                movie_duration_min=movie_duration_min,
                movie_genre=movie_genre,
                tone=tone,
                language=language,
                language_full_name=language_full_name,
                outline_text=outline_text,
                beat_sheet_summary=beat_sheet_summary,
                narrative_constraints_summary=narrative_constraints_summary,
                text_control_summary=text_control_summary,
                sequence_index_summary=sequence_index_summary,
                content_type_guidelines=content_type_guidelines,
                previous_summary=previous_summary,
                max_sentence_words=max_sentence_words,
                cliche_blacklist=cliche_blacklist,
                output_schema_text=output_schema_text,
                output_schema_hash=output_schema_hash,
                prompt_path=prompt_path,
                prompt_hash=prompt_hash,
                model_id=model_id_value,
                temperature=temperature,
                max_tokens=max_tokens,
                params_hash=params_hash,
                inputs_hash=inputs_hash,
                max_retries=max_retries,
                logger=logger,
            )
        )
        llm_calls += segment_calls
        total_tokens_in += seg_in
        total_tokens_out += seg_out
        if segment_log.get("attempts", 0) and cast(int, segment_log.get("attempts", 0)) > 1:
            segments_retried += 1
        if parse_ok:
            parse_success_segments += 1
        completed_segments.append(segment_result)
        generation_log.append(segment_log)

    if parse_success_segments == 0:
        raise ScriptwritingFailure(
            code="SCRIPT_ALL_PARSE_FAILED",
            tier="unrecoverable",
            message="All segments failed JSON parsing",
        )

    needs_review_count = sum(
        1 for seg in completed_segments if bool(seg.get("needs_review", False))
    )
    if needs_review_count == len(completed_segments):
        raise ScriptwritingFailure(
            code="SCRIPT_ALL_SEGMENTS_FAILED",
            tier="unrecoverable",
            message="All segments failed quality checks",
        )
    if needs_review_count * 2 >= len(completed_segments):
        raise ScriptwritingFailure(
            code="SCRIPT_MAJORITY_FAILED",
            tier="degradable",
            message="At least half of segments require manual review",
            details={"needs_review": needs_review_count, "total_segments": len(completed_segments)},
        )

    consistency = run_consistency_check(
        completed_segments,
        generation_params.target_words,
        outline_text=outline_text,
        language=language,
    )

    total_words = sum(_as_int(seg.get("word_count"), default=0) for seg in completed_segments)
    total_text_units = sum(
        count_text_units(_as_str(seg.get("text"), default=""), language)
        for seg in completed_segments
    )
    needs_review_any = any(bool(seg.get("needs_review", False)) for seg in completed_segments)
    estimated_duration_min = round(float(total_text_units) / float(target_wpm), 3)

    script_segments: JsonDict = {
        "schema_version": "2.0",
        "language": language,
        "total_words": total_words,
        "total_segments": len(completed_segments),
        "target_duration_min": _as_float(params.get("target_duration_min"), default=8.0),
        "estimated_duration_min": estimated_duration_min,
        "needs_review_any": needs_review_any,
        "segments": completed_segments,
        "consistency_check": {
            "character_names": consistency.character_names,
            "duplicate_sentences": consistency.duplicate_sentences,
            "total_words_deviation_pct": consistency.total_words_deviation_pct,
            "all_segments_passed": consistency.all_segments_passed,
        },
    }

    for seg in completed_segments:
        seg_id = _as_str(seg.get("id"), default="?")
        shots = seg.get("planned_shots")
        shot_ids = (
            [_as_str(s.get("sequence_id"), default="?") for s in shots]
            if isinstance(shots, list)
            else []
        )
        hints = seg.get("transition_hints")
        hint_count = len(hints) if isinstance(hints, list) else 0
        logger.info(
            "Segment %s: words=%d planned_shots=%s transition_hints=%d pacing=%s budget=%.1fs fixture=%s",
            seg_id,
            _as_int(seg.get("word_count"), default=0),
            shot_ids,
            hint_count,
            _as_str(seg.get("pacing_intent"), default="?"),
            _as_float(seg.get("duration_budget_sec"), default=0),
            bool(seg.get("_from_fixture")),
        )

    _validate_product_schema(script_segments, product_schema_path)

    script_segments_path = output_dir / "script-segments.json"
    script_txt_path = output_dir / "script.txt"
    generation_log_path = output_dir / "generation-log.json"

    _write_json(script_segments_path, script_segments)
    _write_text(script_txt_path, _build_script_text(completed_segments))
    _write_json(
        generation_log_path, {"segments": generation_log, "optional_context": optional_context}
    )

    script_segments_sha = file_sha256(script_segments_path)
    script_txt_sha = file_sha256(script_txt_path)
    generation_log_sha = file_sha256(generation_log_path)

    segments_passed_first_try = sum(
        1
        for seg in completed_segments
        if isinstance(seg.get("quality_flags"), dict)
        and cast(dict[str, object], seg["quality_flags"]).get("passed") is True
        and _as_int(cast(dict[str, object], seg["quality_flags"]).get("retry_count"), default=0)
        == 0
    )
    cliche_total = sum(
        _as_int(
            cast(dict[str, object], seg.get("quality_flags", {})).get("cliche_count"), default=0
        )
        for seg in completed_segments
        if isinstance(seg.get("quality_flags"), dict)
    )

    metrics: JsonDict = {
        "total_segments": len(completed_segments),
        "total_words": total_words,
        "total_text_units": total_text_units,
        "target_words": generation_params.target_words,
        "words_deviation_pct": consistency.total_words_deviation_pct,
        "segments_passed_first_try": segments_passed_first_try,
        "segments_retried": segments_retried,
        "segments_needs_review": needs_review_count,
        "total_llm_calls": llm_calls,
        "total_llm_tokens_in": total_tokens_in,
        "total_llm_tokens_out": total_tokens_out,
        "cliche_count_total": cliche_total,
        "consistency_check_passed": consistency.all_segments_passed,
        "duplicate_sentence_pairs_count": len(consistency.duplicate_sentences),
        "unsupported_entities_count": consistency.unsupported_entities_count,
        "compression_ratio": compression_ratio,
        "compression_ratio_ok": compression_ratio_ok,
        "content_profile_type": content_profile_type,
        "text_control_tempo": cast(str, effective_text_controls["tempo"]),
        "target_wpm_effective": target_wpm,
        "max_sentence_words_effective": max_sentence_words,
        "min_planned_shots_per_segment": _min_planned_shots(completed_segments),
        "segments_with_pacing_intent_pct": _pacing_intent_coverage(completed_segments),
        "total_duration_budget_sec": _total_duration_budget(completed_segments),
        "avg_planned_shots_per_segment": _avg_planned_shots_per_segment(completed_segments),
        "transition_coverage_pct": _transition_coverage_pct(completed_segments),
        "coverage_density_ratio": _coverage_density_ratio(completed_segments),
        "max_uncovered_window_sec": _max_uncovered_window_sec(completed_segments),
        "predicted_gap_ratio_pct": _predicted_gap_ratio_pct(completed_segments),
    }

    provenance: JsonDict = {
        "tool_versions": {
            "model_id": model_id_value,
            "prompt_hash": prompt_hash,
            "output_schema_hash": output_schema_hash,
        },
        "contracts_version": str(manifest.get("schema_version", "1.0")),
        "hostname": _read_hostname(),
    }

    result: JsonDict = {
        "schema_version": "1.0",
        "ok": True,
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": str(manifest.get("run_id", run_id)),
        "attempt": attempt,
        "inputs_hash": inputs_hash,
        "outputs": [
            {
                "role": "script_segments",
                "path": "script-segments.json",
                "sha256": script_segments_sha,
                "contract": "script-segments.schema.json",
            },
            {"role": "script_plain", "path": "script.txt", "sha256": script_txt_sha},
            {"role": "generation_log", "path": "generation-log.json", "sha256": generation_log_sha},
        ],
        "metrics": metrics,
        "provenance": provenance,
        "error": None,
    }
    return result


def _generate_single_segment(
    *,
    llm_root: Path,
    plan: JsonDict,
    total_segments: int,
    movie_title: str,
    movie_duration_min: str,
    movie_genre: str,
    tone: str,
    language: str,
    language_full_name: str,
    outline_text: str,
    beat_sheet_summary: str,
    narrative_constraints_summary: str,
    text_control_summary: str,
    sequence_index_summary: str,
    content_type_guidelines: str,
    previous_summary: str,
    max_sentence_words: int,
    cliche_blacklist: list[str],
    output_schema_text: str,
    output_schema_hash: str,
    prompt_path: Path,
    prompt_hash: str,
    model_id: str,
    temperature: float,
    max_tokens: int,
    params_hash: str,
    inputs_hash: str,
    max_retries: int,
    logger: logging.Logger,
) -> tuple[JsonDict, JsonDict, int, int, int, bool]:
    seg_index = _as_int(plan.get("index"), default=0)
    seg_id = f"seg_{seg_index + 1:03d}"
    section = _as_str(plan.get("section"), default="development")
    section_description = _as_str(
        plan.get("section_description"), default="Build narrative momentum"
    )
    segment_target_words = _as_int(plan.get("target_words"), default=200)
    chapter_id = _as_str(plan.get("chapter_id"), default="")
    chapter_label = _as_str(plan.get("chapter_label"), default="")
    segment_goal = _as_str(plan.get("segment_goal"), default="")
    sequence_id_range = _as_str_list(plan.get("sequence_id_range"))
    time_range = _format_time_range(plan.get("time_range"))
    beat_marker_refs = ", ".join(_as_str_list(plan.get("beat_marker_refs")))
    literal_required_windows = _format_time_windows(plan.get("literal_required_windows"))
    bridge_required_markers = ", ".join(_as_str_list(plan.get("bridge_required_markers")))
    closure_mode = _as_str(plan.get("closure_mode"), default="")
    llm_calls = 0
    total_tokens_in = 0
    total_tokens_out = 0
    retry_feedback = ""
    parse_success = False
    attempt_logs: list[JsonDict] = []
    last_parsed: JsonDict | None = None
    last_raw_text = ""

    for retry_index in range(max_retries + 1):
        dir_name = (
            f"seg_{seg_index:03d}"
            if retry_index == 0
            else f"seg_{seg_index:03d}_retry_{retry_index}"
        )
        segment_dir = llm_root / dir_name
        segment_dir.mkdir(parents=True, exist_ok=True)

        variables: JsonDict = {
            "segment_index": seg_index,
            "total_segments": max(total_segments, 1),
            "movie_title": movie_title,
            "movie_duration_min": movie_duration_min,
            "movie_genre": movie_genre,
            "section_type": section,
            "section_description": section_description,
            "segment_target_words": segment_target_words,
            "chapter_id": chapter_id,
            "chapter_label": chapter_label,
            "segment_goal": segment_goal,
            "chapter_sequence_range": ", ".join(sequence_id_range),
            "chapter_time_range": time_range,
            "chapter_beat_refs": beat_marker_refs,
            "literal_required_windows": literal_required_windows,
            "bridge_required_markers": bridge_required_markers,
            "closure_mode": closure_mode,
            "tone": tone,
            "language_full_name": language_full_name,
            "max_sentence_words": max_sentence_words,
            "cliche_blacklist": ", ".join(cliche_blacklist),
            "movie_outline": outline_text,
            "beat_sheet_summary": beat_sheet_summary,
            "narrative_constraints_summary": narrative_constraints_summary,
            "text_control_summary": text_control_summary,
            "sequence_index_summary": sequence_index_summary,
            "content_type_guidelines": content_type_guidelines,
            "previous_segments_summary": previous_summary,
            "retry_feedback": retry_feedback,
            "output_schema": output_schema_text,
        }

        messages = render_prompt(prompt_path, variables)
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
        request_path = segment_dir / "request.json"
        response_path = segment_dir / "response.json"
        raw_path = segment_dir / "raw.txt"
        parsed_path = segment_dir / "parsed.json"
        validate_path = segment_dir / "validate.json"

        _write_json(request_path, request_payload)

        try:
            response = call_llm(request_path, response_path)
        except Exception as exc:
            raise ScriptwritingFailure(
                code="SCRIPT_LLM_CALL_FAILED",
                tier="retryable",
                message="LLM callback failed",
                details={"segment": seg_id, "retry": retry_index, "error": str(exc)},
            ) from exc

        llm_calls += 1
        usage = _as_dict(response.get("usage"))
        total_tokens_in += _as_int(usage.get("input_tokens"), default=0)
        total_tokens_out += _as_int(usage.get("output_tokens"), default=0)
        model_used = _as_str(response.get("model_id"), default=model_id)
        raw_text = _as_str(response.get("raw_text"), default="")
        last_raw_text = raw_text

        _write_text(raw_path, raw_text)

        parsed = parse_llm_output(raw_text)
        if parsed is None:
            validate_payload: JsonDict = {
                "schema_valid": False,
                "qc_checks": {"json_parse": {"passed": False, "reason": "json_decode_error"}},
                "overall_passed": False,
                "needs_review": retry_index >= max_retries,
                "model_id": model_used,
                "usage": {
                    "input_tokens": _as_int(usage.get("input_tokens"), default=0),
                    "output_tokens": _as_int(usage.get("output_tokens"), default=0),
                },
            }
            _write_json(validate_path, validate_payload)
            attempt_logs.append(
                {
                    "retry": retry_index,
                    "dir": dir_name,
                    "parsed": False,
                    "passed": False,
                    "needs_review": retry_index >= max_retries,
                }
            )
            retry_feedback = "- Output must be valid JSON object matching schema."
            if retry_index >= max_retries:
                break
            continue

        parse_success = True
        normalized_segment = _normalize_segment(
            parsed=parsed,
            seg_index=seg_index,
            seg_id=seg_id,
            section=section,
            retry_count=retry_index,
            language=language,
            plan=plan,
        )
        _write_json(parsed_path, normalized_segment)

        qc_result = check_segment(
            normalized_segment,
            segment_target_words,
            max_sentence_words,
            cliche_blacklist,
            language=language,
        )
        validate_payload = {
            "schema_valid": qc_result.schema_valid,
            "qc_checks": qc_result.qc_checks,
            "overall_passed": qc_result.overall_passed,
            "needs_review": qc_result.needs_review,
            "model_id": model_used,
            "usage": {
                "input_tokens": _as_int(usage.get("input_tokens"), default=0),
                "output_tokens": _as_int(usage.get("output_tokens"), default=0),
            },
        }
        _write_json(validate_path, validate_payload)

        if qc_result.overall_passed:
            normalized_segment["needs_review"] = False
            normalized_segment["quality_flags"] = {
                "passed": True,
                "cliche_count": len(qc_result.cliche_matches),
                "retry_count": retry_index,
            }
            attempt_logs.append(
                {
                    "retry": retry_index,
                    "dir": dir_name,
                    "parsed": True,
                    "passed": True,
                    "needs_review": False,
                }
            )
            return (
                normalized_segment,
                {
                    "segment_id": seg_id,
                    "index": seg_index,
                    "resumed": False,
                    "attempts": retry_index + 1,
                    "passed": True,
                    "needs_review": False,
                    "attempt_logs": attempt_logs,
                },
                llm_calls,
                total_tokens_in,
                total_tokens_out,
                parse_success,
            )

        last_parsed = normalized_segment
        attempt_logs.append(
            {
                "retry": retry_index,
                "dir": dir_name,
                "parsed": True,
                "passed": False,
                "needs_review": retry_index >= max_retries,
                "failed_checks": _failed_check_names(qc_result.qc_checks),
            }
        )
        retry_feedback = _build_retry_feedback(qc_result.qc_checks)
        if retry_index < max_retries:
            logger.info("Segment %s failed QC, retry %s", seg_id, retry_index + 1)

    if last_parsed is None:
        fallback = _build_shell_segment(
            seg_index=seg_index,
            seg_id=seg_id,
            section=section,
            raw_text=last_raw_text,
            retry_count=max_retries,
            plan=plan,
        )
        return (
            fallback,
            {
                "segment_id": seg_id,
                "index": seg_index,
                "resumed": False,
                "attempts": max_retries + 1,
                "passed": False,
                "needs_review": True,
                "attempt_logs": attempt_logs,
            },
            llm_calls,
            total_tokens_in,
            total_tokens_out,
            parse_success,
        )

    last_parsed["needs_review"] = True
    quality_flags = _as_dict(last_parsed.get("quality_flags"))
    last_parsed["quality_flags"] = {
        "passed": False,
        "cliche_count": _as_int(quality_flags.get("cliche_count"), default=0),
        "retry_count": max_retries,
    }
    return (
        last_parsed,
        {
            "segment_id": seg_id,
            "index": seg_index,
            "resumed": False,
            "attempts": max_retries + 1,
            "passed": False,
            "needs_review": True,
            "attempt_logs": attempt_logs,
        },
        llm_calls,
        total_tokens_in,
        total_tokens_out,
        parse_success,
    )


def _normalize_segment(
    *,
    parsed: JsonDict,
    seg_index: int,
    seg_id: str,
    section: str,
    retry_count: int,
    language: str = "en",
    plan: JsonDict | None = None,
) -> JsonDict:
    text = _as_str(parsed.get("text"), default="").strip()
    word_count = count_text_units(text, language)
    if word_count <= 0:
        word_count = _as_int(parsed.get("word_count"), default=1)

    voiceability_raw = _as_dict(parsed.get("voiceability"))
    hard_words = _as_str_list(voiceability_raw.get("hard_words"))
    pronunciation_notes: dict[str, str] = {}
    raw_notes = voiceability_raw.get("pronunciation_notes")
    if isinstance(raw_notes, dict):
        for key, value in cast(dict[object, object], raw_notes).items():
            if isinstance(key, str) and isinstance(value, str):
                pronunciation_notes[key] = value

    planned_shots = _normalize_planned_shots(parsed.get("planned_shots"), plan)
    transition_hints = _normalize_transition_hints(parsed.get("transition_hints"))
    pacing_intent = _as_str(parsed.get("pacing_intent"), default="steady narration pace")
    if len(pacing_intent) < 5:
        pacing_intent = "steady narration pace"
    duration_budget_sec = _as_float(parsed.get("duration_budget_sec"), default=30.0)
    duration_budget_sec = max(5.0, min(300.0, duration_budget_sec))

    raw_gap = _as_float(parsed.get("max_source_gap_sec"), default=0.0)
    max_source_gap_sec: float | None = (
        round(max(10.0, min(45.0, raw_gap)), 1) if raw_gap > 0 else None
    )

    segment: JsonDict = {
        "index": seg_index,
        "id": seg_id,
        "section": section,
        "text": text,
        "word_count": word_count,
        "emotion_label": _as_str(parsed.get("emotion_label"), default="neutral"),
        "visual_intent": _as_str(
            parsed.get("visual_intent"), default="Show contextual visual cues clearly."
        ),
        "shot_hint_keywords": _as_str_list(parsed.get("shot_hint_keywords"))
        or ["wide-shot", "main-scene"],
        "break_points": _as_int_list(parsed.get("break_points")) or [1],
        "voiceability": {
            "max_sentence_words": _as_int(
                voiceability_raw.get("max_sentence_words"), default=max(1, min(25, word_count))
            ),
            "hard_words": hard_words,
            "pronunciation_notes": pronunciation_notes,
        },
        "planned_shots": planned_shots,
        "transition_hints": transition_hints,
        "pacing_intent": pacing_intent,
        "duration_budget_sec": round(duration_budget_sec, 1),
        **({"max_source_gap_sec": max_source_gap_sec} if max_source_gap_sec is not None else {}),
        **(_normalize_segment_entry_transition(parsed.get("segment_entry_transition"))),
        "needs_review": False,
        "quality_flags": {
            "passed": False,
            "cliche_count": 0,
            "retry_count": retry_count,
        },
    }
    _apply_plan_metadata(segment=segment, plan=plan)
    return segment


def _build_shell_segment(
    *,
    seg_index: int,
    seg_id: str,
    section: str,
    raw_text: str,
    retry_count: int,
    plan: JsonDict | None = None,
) -> JsonDict:
    fallback_text = (raw_text or "Segment generation failed; manual rewrite is required.").strip()
    fallback_text = fallback_text[:500]
    if len(fallback_text.split()) < 3:
        fallback_text = fallback_text + " Please rewrite this segment manually now."
    words = fallback_text.split()
    word_count = len(words)
    break_point = 1
    if word_count > 3:
        break_point = min(word_count - 2, 3)

    fallback_planned_shots = _fallback_planned_shots_from_plan(plan)

    segment: JsonDict = {
        "index": seg_index,
        "id": seg_id,
        "section": section,
        "text": fallback_text,
        "word_count": max(1, word_count),
        "emotion_label": "neutral",
        "visual_intent": "Manual review needed to define visual intent for this segment.",
        "shot_hint_keywords": ["wide-shot", "manual-review"],
        "break_points": [max(1, break_point)],
        "voiceability": {
            "max_sentence_words": max(1, min(25, word_count)),
            "hard_words": [],
            "pronunciation_notes": {},
        },
        "planned_shots": fallback_planned_shots,
        "transition_hints": [],
        "pacing_intent": "steady narration pace",
        "duration_budget_sec": 30.0,
        "needs_review": True,
        "quality_flags": {
            "passed": False,
            "cliche_count": 0,
            "retry_count": retry_count,
        },
    }
    _apply_plan_metadata(segment=segment, plan=plan)
    return segment


def _build_retry_feedback(checks: JsonDict) -> str:
    failed = _failed_check_names(checks)
    if not failed:
        return "- Improve overall quality compliance."
    lines = ["- Failed checks:"]
    lines.extend(["  - " + item for item in failed])
    return "\n".join(lines)


def _failed_check_names(checks: JsonDict) -> list[str]:
    failed: list[str] = []
    for key, value in checks.items():
        if not isinstance(value, dict):
            continue
        passed = cast(dict[str, object], value).get("passed")
        if isinstance(passed, bool) and not passed:
            failed.append(key)
    return failed


def _validate_product_schema(payload: JsonDict, schema_path: Path) -> None:
    with schema_path.open("r", encoding="utf-8") as f:
        schema_data = cast(object, json.load(f))
    module = importlib.import_module("jsonschema")
    validator_factory = cast(_SchemaValidatorFactory, getattr(module, "Draft202012Validator"))
    validator = validator_factory(schema_data)
    errors = sorted(list(validator.iter_errors(payload)), key=lambda item: str(item.path))
    if errors:
        raise ScriptwritingFailure(
            code="SCRIPT_ALL_SEGMENTS_FAILED",
            tier="unrecoverable",
            message="script-segments.json failed product schema validation",
            details={"error": str(errors[0].message)},
        )


def _build_script_text(segments: list[JsonDict]) -> str:
    lines: list[str] = []
    for segment in segments:
        text = _as_str(segment.get("text"), default="").strip()
        if text:
            lines.append(text)
    return "\n\n".join(lines) + "\n"


def _load_resumed_segments(llm_root: Path) -> dict[str, JsonDict]:
    resumed: dict[str, JsonDict] = {}
    for segment_dir in llm_root.glob("seg_[0-9][0-9][0-9]"):
        if not segment_dir.is_dir():
            continue
        validate_path = segment_dir / "validate.json"
        parsed_path = segment_dir / "parsed.json"
        if not validate_path.exists() or not parsed_path.exists():
            continue
        try:
            validate_data = _load_json_file(validate_path)
            if bool(validate_data.get("overall_passed", False)):
                resumed[segment_dir.name] = _load_json_file(parsed_path)
        except Exception:
            continue
    return resumed


def _load_optional_inputs(*, inputs: list[JsonDict]) -> JsonDict:
    optional_roles = {
        "beat_sheet",
        "content_profile",
        "narrative_constraints",
        "text_control_profile",
        "emotion_plan",
        "knowledge_base",
        "sequence_index",
    }
    context: JsonDict = {}
    for item in inputs:
        role = _as_str(item.get("role"), default="")
        if role not in optional_roles:
            continue
        path = item.get("path")
        if not isinstance(path, str) or not path:
            continue
        resolved = _resolve_input_path(path)
        if not resolved.exists() or not resolved.is_file():
            continue
        _ensure_sha_if_present(item=item, path=resolved)
        if resolved.suffix.lower() == ".json":
            context[role] = _load_json_file(resolved)
        else:
            context[role] = resolved.read_text(encoding="utf-8")
    return context


def _extract_movie_title(metadata: JsonDict, _metadata_path: Path) -> str:
    # Try format.tags.title first (raw ffprobe data may have it)
    format_data = _as_dict(metadata.get("format"))
    tags = _as_dict(format_data.get("tags"))
    raw_title = _as_str(tags.get("title"), default="")
    if raw_title:
        return raw_title

    # Fallback: extract from source.path (ingest metadata structure)
    source = _as_dict(metadata.get("source"))
    source_path = _as_str(source.get("path"), default="")
    if source_path:
        return Path(source_path).stem

    return "Unknown Title"


def _extract_movie_duration_min(metadata: JsonDict) -> str:
    source = _as_dict(metadata.get("source"))
    duration_sec = _as_float(source.get("duration_sec"), default=0.0)
    if duration_sec <= 0:
        return ""
    return str(round(duration_sec / 60.0, 2))


def _extract_movie_genre(metadata: JsonDict) -> str:
    genre = _as_str(metadata.get("genre"), default="")
    if genre:
        return genre
    return ""


def _summarize_beat_sheet(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    beat_sheet = cast(JsonDict, value)
    chapters = beat_sheet.get("chapters")
    if not isinstance(chapters, list):
        return ""
    lines: list[str] = []
    for item in cast(list[object], chapters[:5]):
        if not isinstance(item, dict):
            continue
        chapter = cast(JsonDict, item)
        label = _as_str(chapter.get("chapter_label"), default="")
        goal = _as_str(chapter.get("segment_goal"), default="")
        refs = ", ".join(_as_str_list(chapter.get("beat_marker_refs")))
        time_range = _format_time_range(chapter.get("time_range"))
        parts = [part for part in [label, goal, refs, time_range] if part]
        if parts:
            lines.append(" - ".join(parts))
    return "\n".join(lines)


def _apply_plan_metadata(*, segment: JsonDict, plan: JsonDict | None) -> None:
    if not isinstance(plan, dict):
        return
    chapter_id = _as_str(plan.get("chapter_id"), default="")
    if chapter_id:
        segment["chapter_id"] = chapter_id
    chapter_label = _as_str(plan.get("chapter_label"), default="")
    if chapter_label:
        segment["chapter_label"] = chapter_label
    segment_goal = _as_str(plan.get("segment_goal"), default="")
    if segment_goal:
        segment["segment_goal"] = segment_goal
    literal_required_windows = _as_list_of_dicts(plan.get("literal_required_windows"))
    if literal_required_windows:
        segment["literal_required_windows"] = literal_required_windows
    bridge_required_markers = _as_str_list(plan.get("bridge_required_markers"))
    if bridge_required_markers:
        segment["bridge_required_markers"] = bridge_required_markers
    closure_mode = _as_str(plan.get("closure_mode"), default="")
    if closure_mode:
        segment["closure_mode"] = closure_mode
    sequence_id_range = _as_str_list(plan.get("sequence_id_range"))
    if sequence_id_range:
        segment["sequence_id_range"] = sequence_id_range
    time_range = _normalize_time_range(plan.get("time_range"))
    if time_range is not None:
        segment["time_range"] = time_range


def _normalize_time_range(value: object) -> JsonDict | None:
    if not isinstance(value, dict):
        return None
    time_range = cast(JsonDict, value)
    start = _as_float(time_range.get("start"), default=0.0)
    end = _as_float(time_range.get("end"), default=0.0)
    if end <= start:
        return None
    return {"start": round(start, 3), "end": round(end, 3)}


def _format_time_range(value: object) -> str:
    time_range = _normalize_time_range(value)
    if time_range is None:
        return ""
    start = _as_float(time_range.get("start"), default=0.0)
    end = _as_float(time_range.get("end"), default=0.0)
    return f"source window {start:.3f}s-{end:.3f}s"


def _format_time_windows(value: object) -> str:
    windows = _as_list_of_dicts(value)
    if not windows:
        return ""
    formatted: list[str] = []
    for window in windows:
        start = _as_float(window.get("start"), default=0.0)
        end = _as_float(window.get("end"), default=0.0)
        if end > start:
            formatted.append(f"{start:.3f}s-{end:.3f}s")
    return ", ".join(formatted)


def _summarize_narrative_constraints(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    constraints = cast(JsonDict, value)
    claim = _as_str(constraints.get("claim"), default="")
    person = _as_str(constraints.get("person"), default="")
    hook_type = _as_str(constraints.get("hook_type"), default="")
    tension_source = _as_str(constraints.get("tension_source"), default="")
    catchphrases = ", ".join(_as_str_list(constraints.get("catchphrases")))
    lines = [
        item
        for item in [
            f"Claim: {claim}" if claim else "",
            f"Person: {person}" if person else "",
            f"Hook type: {hook_type}" if hook_type else "",
            f"Tension source: {tension_source}" if tension_source else "",
            f"Catchphrases: {catchphrases}" if catchphrases else "",
        ]
        if item
    ]
    return "\n".join(lines)


def _summarize_text_control_profile(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    profile = cast(JsonDict, value)
    tempo = _as_str(profile.get("tempo"), default="")
    sentence_length = _as_str(profile.get("sentence_length_preference"), default="")
    connector_set = ", ".join(_as_str_list(profile.get("connector_set")))
    punctuation = _as_str(profile.get("cliffhanger_punctuation"), default="")
    lines = [
        item
        for item in [
            f"Tempo: {tempo}" if tempo else "",
            f"Sentence length: {sentence_length}" if sentence_length else "",
            f"Connector set: {connector_set}" if connector_set else "",
            f"Cliffhanger punctuation: {punctuation}" if punctuation else "",
        ]
        if item
    ]
    return "\n".join(lines)


def _derive_effective_text_controls(
    *, params: JsonDict, text_control_profile: object, language: str
) -> JsonDict:
    profile = cast(JsonDict, text_control_profile) if isinstance(text_control_profile, dict) else {}

    default_target_wpm = 250 if language == "zh" else 150
    target_wpm = max(1, _as_int(params.get("target_wpm"), default=default_target_wpm))
    default_max_sentence = 50 if language == "zh" else 25
    max_sentence_words = _as_int(params.get("max_sentence_words"), default=default_max_sentence)

    tempo = _as_str(profile.get("tempo"), default="")
    sentence_length = _as_str(profile.get("sentence_length_preference"), default="")

    tempo_wpm_map: dict[str, dict[str, int]] = {
        "en": {
            "fast_short": 165,
            "medium_mixed": 150,
            "medium_steady": 145,
            "slow_deliberate": 135,
        },
        "zh": {
            "fast_short": 270,
            "medium_mixed": 250,
            "medium_steady": 240,
            "slow_deliberate": 220,
        },
    }
    sentence_limit_map: dict[str, dict[str, int]] = {
        "en": {"short_dominant": 18, "mixed": 25},
        "zh": {"short_dominant": 35, "mixed": 50},
    }

    language_key = "zh" if language == "zh" else "en"
    target_wpm = tempo_wpm_map.get(language_key, {}).get(tempo, target_wpm)
    max_sentence_words = sentence_limit_map.get(language_key, {}).get(
        sentence_length, max_sentence_words
    )

    return {
        "tempo": tempo,
        "sentence_length_preference": sentence_length,
        "target_wpm": target_wpm,
        "max_sentence_words": max_sentence_words,
    }


def _compute_compression_ratio(*, target_duration_min: float, metadata: JsonDict) -> float:
    source = _as_dict(metadata.get("source"))
    duration_sec = _as_float(source.get("duration_sec"), default=0.0)
    if duration_sec <= 0.0 or target_duration_min <= 0.0:
        return 0.0
    return round(target_duration_min * 60.0 / duration_sec, 3)


def _compression_ratio_within_profile(*, compression_ratio: float, content_profile: object) -> bool:
    if compression_ratio <= 0.0 or not isinstance(content_profile, dict):
        return True
    parameters = _as_dict(cast(JsonDict, content_profile).get("parameters"))
    bounds = _as_dict(parameters.get("compression_ratio"))
    lower = _as_float(bounds.get("min"), default=0.0)
    upper = _as_float(bounds.get("max"), default=0.0)
    if lower <= 0.0 or upper <= 0.0 or upper < lower:
        return True
    return lower <= compression_ratio <= upper


def _extract_content_profile_type(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    return _as_str(cast(JsonDict, value).get("content_type"), default="")


_TEMPLATE_DIR = PROJECT_ROOT / "prompts" / "templates"
_CONTENT_TYPE_MAP: dict[str, str] = {
    "dialogue_sparse": "dialogue_sparse.md",
    "action_heavy": "action_heavy.md",
    "documentary": "documentary.md",
    "original_cut": "original_cut.md",
}


def _load_content_type_template(content_type: str, logger: logging.Logger) -> str:
    if not content_type or content_type not in _CONTENT_TYPE_MAP:
        logger.info("No content-type template for '%s', using base rules only", content_type)
        return ""
    template_file = _TEMPLATE_DIR / _CONTENT_TYPE_MAP[content_type]
    if not template_file.exists():
        logger.warning("Content-type template %s not found", template_file)
        return ""
    text = template_file.read_text(encoding="utf-8").strip()
    if "STATUS: Placeholder" in text:
        logger.info("Content-type template %s is placeholder, skipping", content_type)
        return ""
    logger.info("Loaded content-type template: %s", content_type)
    return text


def _summarize_sequence_index(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    sequences = cast(JsonDict, value).get("sequences")
    if not isinstance(sequences, list):
        return ""
    lines: list[str] = []
    usable_count = 0
    last_usable_end = 0.0
    for item in cast(list[object], sequences):
        if not isinstance(item, dict):
            continue
        seq = cast(JsonDict, item)
        if not seq.get("usable_for_broll", True):
            continue
        usable_count += 1
        seq_id = _as_str(seq.get("id"), default="")
        start = _as_float(seq.get("start_sec"), default=0.0)
        end = _as_float(seq.get("end_sec"), default=0.0)
        dur = _as_float(seq.get("duration_sec"), default=0.0)
        summary = _as_str(seq.get("summary"), default="")
        chars = ", ".join(_as_str_list(seq.get("characters"))) or "-"
        emotions = ", ".join(_as_str_list(seq.get("emotion_tags"))) or "-"
        func = _as_str(seq.get("narrative_function"), default="-")
        trim_head = _as_float(seq.get("trim_head_sec"), default=0.0)
        line = (
            f"- {seq_id}: {start:.1f}s-{end:.1f}s ({dur:.1f}s) "
            f"| chars={chars} | emotion={emotions} | func={func}"
        )
        if trim_head > 0:
            usable_from = start + trim_head
            line += f" | (first {trim_head:.1f}s trimmed, usable from {usable_from:.1f}s)"
        if summary:
            line += f" | {summary[:80]}"
        if seq.get("has_dialogue") and func in ("setup", "escalation", "climax", "resolution"):
            dial_segs = seq.get("dialogue_segments")
            if isinstance(dial_segs, list):
                dial_texts = [
                    _as_str(d.get("text"), default="")
                    for d in cast(list[object], dial_segs[:3])
                    if isinstance(d, dict)
                ]
                dial_combined = " ".join(t for t in dial_texts if t)[:80]
                if dial_combined:
                    line += f' | dialogue: "{dial_combined}"'
        lines.append(line)
        last_usable_end = max(last_usable_end, end)

    if usable_count > 0 and last_usable_end > 0:
        tail_density = sum(
            1
            for item in cast(list[object], sequences)
            if isinstance(item, dict)
            and cast(JsonDict, item).get("usable_for_broll", True)
            and _as_float(cast(JsonDict, item).get("start_sec"), default=0.0)
            > last_usable_end * 0.8
        )
        lines.append("")
        lines.append(
            f"NOTE: {usable_count} usable sequences total. "
            f"Last usable content ends at {last_usable_end:.1f}s. "
            f"Tail zone (>{last_usable_end * 0.8:.0f}s) has {tail_density} sequences "
            f"— {'sparse, budget fewer shots for final segment' if tail_density < 10 else 'adequate coverage'}."
        )

    return "\n".join(lines)


def _normalize_planned_shots(raw: object, plan: JsonDict | None) -> list[JsonDict]:
    """Normalize LLM output planned_shots to valid structure."""
    if isinstance(raw, list):
        shots: list[JsonDict] = []
        for item in cast(list[object], raw):
            if not isinstance(item, dict):
                continue
            shot = cast(JsonDict, item)
            seq_id = _as_str(shot.get("sequence_id"), default="")
            reason = _as_str(shot.get("reason"), default="visual match")
            priority = _as_str(shot.get("priority"), default="preferred")
            if priority not in ("must_use", "preferred", "optional"):
                priority = "preferred"
            if seq_id:
                shots.append({"sequence_id": seq_id, "reason": reason, "priority": priority})
        if shots:
            return shots
    return _fallback_planned_shots_from_plan(plan)


def _normalize_transition_hints(raw: object) -> list[JsonDict]:
    """Normalize LLM output transition_hints to valid structure."""
    if not isinstance(raw, list):
        return []
    hints: list[JsonDict] = []
    for item in cast(list[object], raw):
        if not isinstance(item, dict):
            continue
        hint = cast(JsonDict, item)
        after_idx = _as_int(hint.get("after_shot_index"), default=-1)
        t_type = _as_str(hint.get("type"), default="cut")
        reason = _as_str(hint.get("reason"), default="natural transition")
        if t_type not in ("cut", "dissolve", "fade_in", "fade_out"):
            t_type = "cut"
        if after_idx >= 0:
            hints.append({"after_shot_index": after_idx, "type": t_type, "reason": reason})
    return hints


def _normalize_segment_entry_transition(raw: object) -> JsonDict:
    """Normalize LLM output segment_entry_transition to valid structure.

    Returns a dict with the key ``segment_entry_transition`` when valid data is
    present, or an empty dict so the caller can unpack with ``**``.
    — Jimi
    """
    if not isinstance(raw, dict):
        return {}
    entry = cast(JsonDict, raw)
    t_type = _as_str(entry.get("type"), default="")
    if t_type not in ("cut", "dissolve", "fade_in", "fade_out"):
        return {}
    reason = _as_str(entry.get("reason"), default="segment boundary transition")
    if len(reason) < 2:
        reason = "segment boundary transition"
    result: JsonDict = {"type": t_type, "reason": reason}
    raw_duration = entry.get("duration")
    if raw_duration is not None:
        duration = _as_float(raw_duration, default=0.0)
        if 0.1 <= duration <= 2.0:
            result["duration"] = round(duration, 1)
    return {"segment_entry_transition": result}


def _fallback_planned_shots_from_plan(plan: JsonDict | None) -> list[JsonDict]:
    """Build fallback planned_shots from segment plan's sequence_id_range."""
    if isinstance(plan, dict):
        seq_range = _as_str_list(plan.get("sequence_id_range"))
        if seq_range:
            return [
                {
                    "sequence_id": seq_range[0],
                    "reason": "fallback from plan",
                    "priority": "preferred",
                }
            ]
    return [{"sequence_id": "seq_001", "reason": "default fallback", "priority": "optional"}]


def _min_planned_shots(segments: list[JsonDict]) -> int:
    """Return minimum number of planned_shots across all segments."""
    if not segments:
        return 0
    counts = []
    for seg in segments:
        shots = seg.get("planned_shots")
        counts.append(len(shots) if isinstance(shots, list) else 0)
    return min(counts) if counts else 0


def _avg_planned_shots_per_segment(segments: list[JsonDict]) -> float:
    """Return average number of planned_shots across all segments."""
    if not segments:
        return 0.0
    counts = []
    for seg in segments:
        shots = seg.get("planned_shots")
        counts.append(len(shots) if isinstance(shots, list) else 0)
    return round(sum(counts) / len(counts), 1) if counts else 0.0


def _transition_coverage_pct(segments: list[JsonDict]) -> float:
    """Return percentage of planned_shot boundaries covered by transition_hints."""
    total_boundaries = 0
    covered_boundaries = 0
    for seg in segments:
        shots = seg.get("planned_shots")
        hints = seg.get("transition_hints")
        shot_count = len(shots) if isinstance(shots, list) else 0
        hint_count = len(hints) if isinstance(hints, list) else 0
        boundaries = max(0, shot_count - 1)
        total_boundaries += boundaries
        covered_boundaries += min(hint_count, boundaries)
    if total_boundaries <= 0:
        return 100.0
    return round(covered_boundaries / total_boundaries * 100.0, 1)


def _coverage_density_ratio(segments: list[JsonDict], target_avg_clip_sec: float = 4.0) -> float:
    """Ratio of planned_shots to estimated clip need (based on duration budget and target clip length)."""
    total_shots = 0
    total_estimated_clips = 0
    for seg in segments:
        shots = seg.get("planned_shots")
        total_shots += len(shots) if isinstance(shots, list) else 0
        budget = _as_float(seg.get("duration_budget_sec"), default=60.0)
        total_estimated_clips += max(1, int(budget / target_avg_clip_sec))
    if total_estimated_clips <= 0:
        return 1.0
    return round(total_shots / total_estimated_clips, 3)


def _max_uncovered_window_sec(segments: list[JsonDict]) -> float:
    """Find the largest gap in source timeline not covered by any planned_shot."""
    max_gap = 0.0
    for seg in segments:
        shots = seg.get("planned_shots")
        time_range = seg.get("time_range")
        if not isinstance(shots, list) or not shots:
            # Entire segment is uncovered
            if isinstance(time_range, dict):
                seg_dur = _as_float(time_range.get("end"), default=0.0) - _as_float(
                    time_range.get("start"), default=0.0
                )
                max_gap = max(max_gap, seg_dur)
            continue
        # For simplicity, estimate based on duration_budget / shot_count
        budget = _as_float(seg.get("duration_budget_sec"), default=60.0)
        shot_count = len(shots)
        if shot_count > 0:
            avg_window = budget / shot_count
            max_gap = max(max_gap, avg_window)
    return round(max_gap, 1)


def _predicted_gap_ratio_pct(segments: list[JsonDict], target_avg_clip_sec: float = 4.0) -> float:
    """Predict the gap_bridge ratio Module 09 would produce given current planned_shots density."""
    total_shots = 0
    total_estimated_clips = 0
    for seg in segments:
        shots = seg.get("planned_shots")
        total_shots += len(shots) if isinstance(shots, list) else 0
        budget = _as_float(seg.get("duration_budget_sec"), default=60.0)
        total_estimated_clips += max(1, int(budget / target_avg_clip_sec))
    if total_estimated_clips <= 0:
        return 0.0
    gap_clips = max(0, total_estimated_clips - total_shots)
    return round(gap_clips / total_estimated_clips * 100.0, 1)


def _pacing_intent_coverage(segments: list[JsonDict]) -> float:
    """Return percentage of segments that have a valid pacing_intent."""
    if not segments:
        return 0.0
    count = sum(
        1
        for seg in segments
        if isinstance(seg.get("pacing_intent"), str) and len(str(seg.get("pacing_intent"))) >= 5
    )
    return round(count / len(segments) * 100.0, 1)


def _total_duration_budget(segments: list[JsonDict]) -> float:
    """Return sum of duration_budget_sec across all segments."""
    total = 0.0
    for seg in segments:
        val = seg.get("duration_budget_sec")
        if isinstance(val, (int, float)):
            total += float(val)
    return round(total, 1)


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if str(manifest.get("module_name", "")) != MODULE_NAME:
        raise ScriptwritingFailure(
            code="SCRIPT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest module_name mismatch",
            details={"expected": MODULE_NAME},
        )

    params = _as_dict(manifest.get("params"))
    language = _as_str(params.get("language"), default="en")
    supported_languages = {"en", "zh"}
    if language not in supported_languages:
        raise ScriptwritingFailure(
            code="SCRIPT_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Unsupported language '{language}', must be one of {sorted(supported_languages)}",
        )
    target_duration_min = _as_float(params.get("target_duration_min"), default=0.0)
    if target_duration_min < 3 or target_duration_min > 15:
        raise ScriptwritingFailure(
            code="SCRIPT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="target_duration_min must be within [3, 15]",
        )

    roles = {str(item.get("role", "")) for item in _as_inputs(manifest.get("inputs"))}
    required_roles = {
        "media_metadata",
        "movie_outline",
        "beat_sheet",
        "text_control_profile",
        "sequence_index",
    }
    if not required_roles.issubset(roles):
        raise ScriptwritingFailure(
            code="SCRIPT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="inputs missing required roles",
            details={"required": sorted(required_roles), "actual": sorted(roles)},
        )


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists() or not path.is_file():
        raise ScriptwritingFailure(
            code="SCRIPT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input manifest not found",
            details={"path": str(path)},
        )
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise ScriptwritingFailure(
            code="SCRIPT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input manifest must be a JSON object",
        )
    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:
        raise ScriptwritingFailure(
            code="SCRIPT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest schema validation failed",
            details={"validation_error": str(exc)},
        ) from exc
    return manifest


def _find_input(inputs: list[JsonDict], *, role: str) -> JsonDict:
    for item in inputs:
        if item.get("role") != role:
            continue
        path = item.get("path")
        if isinstance(path, str) and path:
            return item
        break
    raise ScriptwritingFailure(
        code="SCRIPT_INVALID_MANIFEST",
        tier="unrecoverable",
        message="Input role missing or invalid path",
        details={"role": role},
    )


def _resolve_input_path(path_text: str) -> Path:
    path = Path(path_text).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (PROJECT_ROOT / path).resolve()


def _ensure_input_exists(*, path: Path, role: str) -> None:
    if not path.exists() or not path.is_file():
        raise ScriptwritingFailure(
            code="SCRIPT_FILE_NOT_FOUND",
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
        raise ScriptwritingFailure(
            code="SCRIPT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input sha256 mismatch",
            details={"path": str(path), "expected": expected, "actual": actual},
        )


def _clean_outputs(*, output_dir: Path, run_id: str) -> None:
    for name in ("script-segments.json", "script.txt", "generation-log.json", "result.json"):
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
        raise ScriptwritingFailure(
            code="SCRIPT_INVALID_MANIFEST",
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


def _as_list_of_dicts(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    result: list[JsonDict] = []
    for item in cast(list[object], value):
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


def _as_int_list(value: object) -> list[int]:
    if not isinstance(value, list):
        return []
    result: list[int] = []
    for item in cast(list[object], value):
        if isinstance(item, int):
            result.append(item)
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
