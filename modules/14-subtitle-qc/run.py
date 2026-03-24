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

MODULE_NAME = "14-subtitle-qc"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_DEGRADED = 20
EXIT_UNRECOVERABLE = 30

TIER_RETRYABLE = "retryable"
TIER_DEGRADED = "degradable"
TIER_UNRECOVERABLE = "unrecoverable"

_SUBTITLE_QC_DEFAULTS: dict[str, dict[str, int | float]] = {
    "en": {"max_chars_per_line": 42, "max_reading_speed_cps": 20.0},
    "zh": {"max_chars_per_line": 18, "max_reading_speed_cps": 9.0},
}


class SubtitleFailure(RuntimeError):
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
    except SubtitleFailure as exc:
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
            code="SUBTITLE_UNEXPECTED",
            tier=TIER_UNRECOVERABLE,
            message=f"Unexpected error: {exc}",
            details={"error_type": type(exc).__name__},
        )
        _ = write_result(output_dir, failure_result)
        return EXIT_UNRECOVERABLE


def _execute(
    *, manifest: JsonDict, output_dir: Path, run_id: str, resume: bool, logger: logging.Logger
) -> JsonDict:
    _ = resume
    logger.info("Validating subtitle inputs")
    _validate_manifest_contract(manifest)

    attempt = _as_int(manifest.get("attempt"), default=1)
    params = _as_dict(manifest.get("params"))
    inputs = _as_inputs(manifest.get("inputs"))
    inputs_hash = _manifest_inputs_hash(manifest)

    language = _as_str(params.get("language"), default="en")
    lang_defaults = _SUBTITLE_QC_DEFAULTS.get(language, _SUBTITLE_QC_DEFAULTS["en"])
    default_max_chars = int(lang_defaults["max_chars_per_line"])
    default_max_cps = float(lang_defaults["max_reading_speed_cps"])
    max_chars_per_line = max(
        10, _as_int(params.get("max_chars_per_line"), default=default_max_chars)
    )
    max_reading_speed_cps = max(
        5.0, _as_float(params.get("max_reading_speed_cps"), default=default_max_cps)
    )
    max_lines = max(1, _as_int(params.get("max_lines"), default=2))

    script_item = _find_input(inputs, role="script_segments")
    timestamps_item = _find_input(inputs, role="voiceover_timestamps")
    content_profile_item = _find_optional_input(inputs, role="content_profile")

    script_path = _resolve_input_path(_as_str(script_item.get("path"), default=""))
    timestamps_path = _resolve_input_path(_as_str(timestamps_item.get("path"), default=""))
    _ensure_input_exists(path=script_path, role="script_segments")
    _ensure_input_exists(path=timestamps_path, role="voiceover_timestamps")
    _ensure_sha_if_present(item=script_item, path=script_path)
    _ensure_sha_if_present(item=timestamps_item, path=timestamps_path)

    content_profile: JsonDict | None = None
    if content_profile_item is not None:
        content_profile_path = _resolve_input_path(
            _as_str(content_profile_item.get("path"), default="")
        )
        _ensure_input_exists(path=content_profile_path, role="content_profile")
        _ensure_sha_if_present(item=content_profile_item, path=content_profile_path)
        content_profile = _load_json_object(content_profile_path, code="SUBTITLE_INVALID_PROFILE")

    max_reading_speed_cps = _resolve_max_reading_speed_cps(
        params=params,
        content_profile=content_profile,
        default_limit=default_max_cps,
    )

    script_data = _load_json_object(script_path, code="SUBTITLE_INVALID_SCRIPT")
    timestamps_data = _load_json_object(timestamps_path, code="SUBTITLE_INVALID_TIMESTAMPS")

    generator_module = importlib.import_module("lib.generator")
    qc_module = importlib.import_module("lib.qc")
    formatter_module = importlib.import_module("lib.formatter")

    generate_subtitles = cast(
        Callable[[JsonDict, JsonDict, JsonDict], list[JsonDict]],
        getattr(generator_module, "generate_subtitles"),
    )
    run_qc_checks = cast(
        Callable[[list[JsonDict], JsonDict], JsonDict],
        getattr(qc_module, "run_qc_checks"),
    )
    format_srt = cast(Callable[[list[JsonDict]], str], getattr(formatter_module, "format_srt"))
    format_vtt = cast(Callable[[list[JsonDict]], str], getattr(formatter_module, "format_vtt"))
    validate_srt = cast(Callable[[str], bool], getattr(formatter_module, "validate_srt"))
    validate_vtt = cast(Callable[[str], bool], getattr(formatter_module, "validate_vtt"))

    entries = generate_subtitles(timestamps_data, script_data, params)
    if not entries:
        raise SubtitleFailure(
            code="SUBTITLE_EMPTY_ENTRIES",
            tier=TIER_UNRECOVERABLE,
            message="No subtitle entries generated from voiceover timestamps",
        )

    qc_params: JsonDict = {
        "language": language,
        "max_chars_per_line": max_chars_per_line,
        "max_reading_speed_cps": max_reading_speed_cps,
        "max_lines": max_lines,
        "__script_data": script_data,
        "__timestamps_data": timestamps_data,
    }
    qc_report = run_qc_checks(entries, qc_params)
    fixed_entries = _as_inputs(qc_report.get("entries"))

    srt_content = format_srt(fixed_entries)
    vtt_content = format_vtt(fixed_entries)
    if not validate_srt(srt_content):
        raise SubtitleFailure(
            code="SUBTITLE_SRT_INVALID",
            tier=TIER_UNRECOVERABLE,
            message="Generated SRT failed validation",
        )
    if not validate_vtt(vtt_content):
        raise SubtitleFailure(
            code="SUBTITLE_VTT_INVALID",
            tier=TIER_UNRECOVERABLE,
            message="Generated VTT failed validation",
        )

    srt_path = output_dir / "subtitles.srt"
    vtt_path = output_dir / "subtitles.vtt"
    qc_path = output_dir / "qc-report.json"
    _ = srt_path.write_text(srt_content, encoding="utf-8")
    _ = vtt_path.write_text(vtt_content, encoding="utf-8")
    _write_json(qc_path, qc_report)

    outputs: list[JsonDict] = [
        {
            "role": "subtitles_srt",
            "path": "subtitles.srt",
            "sha256": file_sha256(srt_path),
        },
        {
            "role": "subtitles_vtt",
            "path": "subtitles.vtt",
            "sha256": file_sha256(vtt_path),
        },
        {
            "role": "qc_report",
            "path": "qc-report.json",
            "sha256": file_sha256(qc_path),
        },
    ]

    checks = _as_dict(qc_report.get("checks"))
    summary = _as_dict(qc_report.get("summary"))
    auto_fixes = _as_dict(qc_report.get("auto_fixes"))
    source_text_quality = _as_dict(checks.get("source_text_quality"))
    completeness = _as_dict(checks.get("completeness"))
    missing = completeness.get("missing")
    expected_total = _count_expected_sentences(script_data)
    missing_list = cast(list[object], missing) if isinstance(missing, list) else []
    missing_count = len(missing_list)
    coverage_pct = 100.0
    if expected_total > 0:
        coverage_pct = ((expected_total - missing_count) / float(expected_total)) * 100.0

    subtitles_config = _as_list_of_dicts(params.get("subtitles_config"))
    has_translation = len(subtitles_config) >= 2
    translation_degraded = False
    translation_empty_entries = 0
    translation_entry_match_pct = 0.0
    translation_chars_per_line_pass_pct = 0.0
    font_precheck = "not_applicable"

    if has_translation:
        translator_module = importlib.import_module("lib.translator")
        ass_module = importlib.import_module("lib.ass_formatter")
        translate_entries_fn = cast(
            Callable[..., list[JsonDict]], getattr(translator_module, "translate_entries")
        )
        format_ass_fn = cast(Callable[..., str], getattr(ass_module, "format_ass"))
        check_font_fn = cast(
            Callable[[], dict[str, object]], getattr(ass_module, "check_font_availability")
        )

        primary_sub = subtitles_config[0]
        translated_sub = subtitles_config[1]
        primary_lang = _as_str(primary_sub.get("lang"), default=language)
        primary_position = _as_str(primary_sub.get("position"), default="bottom")
        translated_lang = _as_str(translated_sub.get("lang"), default="")
        translated_position = _as_str(translated_sub.get("position"), default="top")

        translated_entries: list[JsonDict] = []
        try:
            work_dir = output_dir / "tmp"
            raw_translations = translate_entries_fn(
                fixed_entries,
                source_language=primary_lang,
                target_language=translated_lang,
                work_dir=work_dir,
            )
            translation_empty_entries = sum(
                1 for t in raw_translations if not _as_str(t.get("text"), default="").strip()
            )
            translated_entries = _merge_translations(fixed_entries, raw_translations)
            logger.info("Translation completed: %d entries", len(translated_entries))
        except Exception as exc:
            is_retryable = getattr(exc, "retryable", False)
            if is_retryable:
                raise SubtitleFailure(
                    code="SUBTITLE_TRANSLATION_RETRYABLE",
                    tier=TIER_RETRYABLE,
                    message=f"Translation failed (retryable): {exc}",
                    details={"outputs": outputs},
                )
            logger.warning("Translation failed (degraded): %s", exc)
            translation_degraded = True

        if translated_entries and not translation_degraded:
            translation_entry_match_pct = round(
                (len(translated_entries) / max(1, len(fixed_entries))) * 100.0, 3
            )
            trans_defaults = _SUBTITLE_QC_DEFAULTS.get(translated_lang, _SUBTITLE_QC_DEFAULTS["en"])
            trans_max_chars = int(trans_defaults["max_chars_per_line"])
            pass_count = sum(
                1
                for e in translated_entries
                if all(
                    len(line) <= trans_max_chars
                    for line in _as_str(e.get("text"), default="").split("\n")
                    if line
                )
            )
            translation_chars_per_line_pass_pct = round(
                (pass_count / max(1, len(translated_entries))) * 100.0, 3
            )

            translated_srt_content = format_srt(translated_entries)
            translated_srt_path = output_dir / "subtitles-translated.srt"
            _ = translated_srt_path.write_text(translated_srt_content, encoding="utf-8")
            outputs.append(
                {
                    "role": "subtitles_translated_srt",
                    "path": "subtitles-translated.srt",
                    "sha256": file_sha256(translated_srt_path),
                }
            )

        font_result = check_font_fn()
        font_precheck = _as_str(font_result.get("status"), default="skipped")

        if not translation_degraded and translated_entries:
            ass_content = format_ass_fn(
                fixed_entries,
                translated_entries,
                primary_language=primary_lang,
                primary_position=primary_position,
                translated_language=translated_lang,
                translated_position=translated_position,
            )
        else:
            ass_content = format_ass_fn(
                fixed_entries,
                None,
                primary_language=primary_lang,
                primary_position=primary_position,
            )

        ass_path = output_dir / "subtitles.ass"
        _ = ass_path.write_text(ass_content, encoding="utf-8")
        outputs.append(
            {
                "role": "subtitles_ass",
                "path": "subtitles.ass",
                "sha256": file_sha256(ass_path),
            }
        )

    subtitle_languages_count = 1
    if has_translation and not translation_degraded and translation_entry_match_pct > 0:
        subtitle_languages_count = len(subtitles_config)

    # F1: Non-translation mode → pass-by-default metrics for gate hard checks
    if not has_translation:
        translation_entry_match_pct = 100.0
        translation_chars_per_line_pass_pct = 100.0

    # F2: Strict language count match — expected vs actual
    expected_subtitle_languages = len(subtitles_config) if subtitles_config else 1
    subtitle_languages_match = subtitle_languages_count == expected_subtitle_languages

    metrics: JsonDict = {
        "total_entries": _as_int(summary.get("total_entries"), default=len(fixed_entries)),
        "total_duration_sec": round(_compute_total_duration(fixed_entries), 3),
        "checks_passed": _as_int(summary.get("checks_passed"), default=0),
        "checks_failed": _as_int(summary.get("checks_failed"), default=0),
        "auto_fixes_applied": _as_int(auto_fixes.get("total"), default=0),
        "overflow_splits": _as_int(auto_fixes.get("overflow_splits"), default=0),
        "lines_broken": _as_int(auto_fixes.get("lines_broken"), default=0),
        "speed_splits": _as_int(auto_fixes.get("speed_splits"), default=0),
        "overlaps_fixed": _as_int(auto_fixes.get("overlaps_fixed"), default=0),
        "avg_reading_speed_cps": round(_avg_reading_speed(fixed_entries), 3),
        "max_reading_speed_cps": round(_max_reading_speed(fixed_entries), 3),
        "reading_speed_limit_cps": round(max_reading_speed_cps, 3),
        "coverage_pct": round(max(0.0, min(100.0, coverage_pct)), 3),
        "source_text_anomaly_count": len(
            cast(list[object], source_text_quality.get("anomalies", []))
        )
        if isinstance(source_text_quality.get("anomalies"), list)
        else 0,
        "has_translation": has_translation,
        "translation_degraded": translation_degraded,
        "translation_entry_match_pct": translation_entry_match_pct,
        "translation_chars_per_line_pass_pct": translation_chars_per_line_pass_pct,
        "translation_empty_entries": translation_empty_entries,
        "subtitle_languages_count": subtitle_languages_count,
        "subtitle_languages_match": subtitle_languages_match,
        "font_precheck": font_precheck,
        "voiceover_sync_max_drift_sec": _voiceover_sync_max_drift(qc_report),
        "voiceover_sync_violations_count": _voiceover_sync_violation_count(qc_report),
    }

    provenance: JsonDict = {
        "tool_versions": {},
        "contracts_version": "1.0",
        "hostname": socket.gethostname(),
    }

    failed_checks = [
        name
        for name in (
            "chars_per_line",
            "max_lines",
            "reading_speed",
            "time_overlap",
            "sync_drift",
            "completeness",
        )
        if not _check_passed(checks, name)
    ]
    if failed_checks:
        raise SubtitleFailure(
            code="SUBTITLE_QC_DEGRADED",
            tier=TIER_DEGRADED,
            message=f"Subtitle QC failed checks: {', '.join(failed_checks)}",
            details={
                "failed_checks": failed_checks,
                "outputs": outputs,
                "metrics": metrics,
                "provenance": provenance,
            },
        )

    if translation_degraded:
        raise SubtitleFailure(
            code="SUBTITLE_TRANSLATION_DEGRADED",
            tier=TIER_DEGRADED,
            message="Translation failed — primary subtitles only",
            details={
                "outputs": outputs,
                "metrics": metrics,
                "provenance": provenance,
            },
        )

    result: JsonDict = {
        "schema_version": "1.0",
        "ok": True,
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": str(manifest.get("run_id", run_id)),
        "attempt": attempt,
        "inputs_hash": inputs_hash,
        "outputs": outputs,
        "metrics": metrics,
        "provenance": provenance,
        "error": None,
    }
    return result


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if _as_str(manifest.get("module_name"), default="") != MODULE_NAME:
        raise SubtitleFailure(
            code="SUBTITLE_INVALID_MANIFEST",
            tier=TIER_UNRECOVERABLE,
            message="Manifest validation failed: module_name mismatch",
            details={"validation_error": f"module_name must be {MODULE_NAME}"},
        )
    roles = {_as_str(item.get("role"), default="") for item in _as_inputs(manifest.get("inputs"))}
    required = {"script_segments", "voiceover_timestamps"}
    if not required.issubset(roles):
        raise SubtitleFailure(
            code="SUBTITLE_INVALID_MANIFEST",
            tier=TIER_UNRECOVERABLE,
            message="Manifest validation failed: missing required inputs",
            details={"validation_error": f"inputs must include {sorted(required)}"},
        )


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists() or not path.is_file():
        raise SubtitleFailure(
            code="SUBTITLE_INVALID_MANIFEST",
            tier=TIER_UNRECOVERABLE,
            message=f"Manifest validation failed: Input manifest not found: {path}",
            details={"validation_error": "input-manifest missing"},
        )
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise SubtitleFailure(
            code="SUBTITLE_INVALID_MANIFEST",
            tier=TIER_UNRECOVERABLE,
            message="Manifest validation failed: manifest must be object",
            details={"validation_error": "input-manifest must be JSON object"},
        )
    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:
        raise SubtitleFailure(
            code="SUBTITLE_INVALID_MANIFEST",
            tier=TIER_UNRECOVERABLE,
            message=f"Manifest validation failed: {exc}",
            details={"validation_error": str(exc)},
        ) from exc
    return manifest


def _load_json_object(path: Path, *, code: str) -> JsonDict:
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise SubtitleFailure(
            code=code,
            tier=TIER_UNRECOVERABLE,
            message=f"Input payload must be object: {path}",
        )
    return cast(JsonDict, data)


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


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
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


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


def _as_inputs(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        raise SubtitleFailure(
            code="SUBTITLE_INVALID_MANIFEST",
            tier=TIER_UNRECOVERABLE,
            message="Manifest validation failed: inputs must be array",
            details={"validation_error": "inputs must be array"},
        )
    result: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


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
    if tier == TIER_RETRYABLE:
        return EXIT_RETRYABLE
    if tier == TIER_DEGRADED:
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


def _find_input(inputs: list[JsonDict], *, role: str) -> JsonDict:
    for item in inputs:
        if item.get("role") == role:
            path = item.get("path")
            if isinstance(path, str) and path:
                return item
            break
    raise SubtitleFailure(
        code="SUBTITLE_INVALID_MANIFEST",
        tier=TIER_UNRECOVERABLE,
        message=f"Manifest validation failed: missing {role} path",
        details={"validation_error": f"role={role} must include non-empty path"},
    )


def _find_optional_input(inputs: list[JsonDict], *, role: str) -> JsonDict | None:
    for item in inputs:
        if item.get("role") == role:
            return item
    return None


def _resolve_max_reading_speed_cps(
    *,
    params: JsonDict,
    content_profile: JsonDict | None,
    default_limit: float,
) -> float:
    manifest_limit = max(5.0, _as_float(params.get("max_reading_speed_cps"), default=default_limit))
    if not isinstance(content_profile, dict):
        return manifest_limit

    profile_params = _as_dict(content_profile.get("parameters"))
    profile_limit = _as_float(profile_params.get("max_subtitle_cps"), default=manifest_limit)
    if profile_limit <= 0.0:
        return manifest_limit
    return max(5.0, min(manifest_limit, profile_limit))


def _resolve_input_path(path_text: str) -> Path:
    path = Path(path_text).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (PROJECT_ROOT / path).resolve()


def _ensure_input_exists(*, path: Path, role: str) -> None:
    if not path.exists() or not path.is_file():
        raise SubtitleFailure(
            code="SUBTITLE_FILE_NOT_FOUND",
            tier=TIER_UNRECOVERABLE,
            message=f"Input file not found: {path}",
            details={"role": role, "path": str(path)},
        )


def _ensure_sha_if_present(*, item: JsonDict, path: Path) -> None:
    expected = item.get("sha256")
    if not isinstance(expected, str) or not expected:
        return
    actual = file_sha256(path)
    if actual != expected:
        raise SubtitleFailure(
            code="SUBTITLE_INVALID_MANIFEST",
            tier=TIER_UNRECOVERABLE,
            message="Manifest validation failed: sha256 mismatch",
            details={"validation_error": f"sha256 mismatch for {path}"},
        )


def _clean_outputs(output_dir: Path) -> None:
    for file_name in (
        "result.json",
        "subtitles.srt",
        "subtitles.vtt",
        "subtitles.ass",
        "subtitles-translated.srt",
        "qc-report.json",
    ):
        target = output_dir / file_name
        if target.exists():
            target.unlink()
    tmp_dir = output_dir / "tmp"
    if tmp_dir.exists() and tmp_dir.is_dir():
        shutil.rmtree(tmp_dir)


def _write_json(path: Path, payload: JsonDict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


def _check_passed(checks: JsonDict, name: str) -> bool:
    payload = _as_dict(checks.get(name))
    return bool(payload.get("passed", False))


def _count_expected_sentences(script_data: JsonDict) -> int:
    segments = script_data.get("segments")
    if not isinstance(segments, list):
        return 0
    total = 0
    split_module = importlib.import_module("lib.qc")
    split_fn = cast(Callable[[str], list[str]], getattr(split_module, "_split_sentences"))
    for segment in cast(list[object], segments):
        if not isinstance(segment, dict):
            continue
        segment_dict = cast(JsonDict, segment)
        text = _as_str(segment_dict.get("text"), default="").strip()
        if not text:
            continue
        total += len(split_fn(text))
    return total


def _compute_total_duration(entries: list[JsonDict]) -> float:
    if not entries:
        return 0.0
    start = min(_as_float(item.get("start_sec"), default=0.0) for item in entries)
    end = max(_as_float(item.get("end_sec"), default=0.0) for item in entries)
    return max(0.0, end - start)


def _reading_speed(entry: JsonDict) -> float:
    text = _as_str(entry.get("text"), default="").replace("\n", "")
    start = _as_float(entry.get("start_sec"), default=0.0)
    end = _as_float(entry.get("end_sec"), default=0.0)
    duration = max(0.001, end - start)
    return len(text) / duration


def _avg_reading_speed(entries: list[JsonDict]) -> float:
    if not entries:
        return 0.0
    values = [_reading_speed(item) for item in entries]
    return sum(values) / float(len(values))


def _max_reading_speed(entries: list[JsonDict]) -> float:
    if not entries:
        return 0.0
    return max(_reading_speed(item) for item in entries)


def _voiceover_sync_max_drift(qc_report: JsonDict) -> float:
    checks = _as_dict(qc_report.get("checks"))
    vs = _as_dict(checks.get("voiceover_sync"))
    violations = vs.get("violations")
    if not isinstance(violations, list) or not violations:
        return 0.0
    return max(
        abs(_as_float(v.get("drift_sec"), default=0.0)) for v in cast(list[JsonDict], violations)
    )


def _voiceover_sync_violation_count(qc_report: JsonDict) -> int:
    checks = _as_dict(qc_report.get("checks"))
    vs = _as_dict(checks.get("voiceover_sync"))
    violations = vs.get("violations")
    if not isinstance(violations, list):
        return 0
    return len(cast(list[object], violations))


def _as_list_of_dicts(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    output: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            output.append(cast(JsonDict, item))
    return output


def _merge_translations(
    source_entries: list[JsonDict], translations: list[JsonDict]
) -> list[JsonDict]:
    trans_map: dict[int, str] = {}
    for t in translations:
        idx = _as_int(t.get("index"), default=-1)
        text = _as_str(t.get("text"), default="").strip()
        if idx >= 0 and text:
            trans_map[idx] = text

    result: list[JsonDict] = []
    for entry in source_entries:
        idx = _as_int(entry.get("index"), default=0)
        translated_text = trans_map.get(idx)
        if translated_text:
            result.append(
                {
                    "index": idx,
                    "start_sec": _as_float(entry.get("start_sec"), default=0.0),
                    "end_sec": _as_float(entry.get("end_sec"), default=0.0),
                    "text": translated_text,
                    "segment_id": _as_str(entry.get("segment_id"), default=""),
                    "sentence_index": _as_int(entry.get("sentence_index"), default=0),
                }
            )
    return result


if __name__ == "__main__":
    raise SystemExit(main())
