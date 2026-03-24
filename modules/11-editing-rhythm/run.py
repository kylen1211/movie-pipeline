from __future__ import annotations

# Author: Jimi

import argparse
import hashlib
import importlib
import json
import logging
import shutil
import subprocess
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

_mapper = importlib.import_module("lib.mapper")
_layout = importlib.import_module("lib.layout")
_rhythm = importlib.import_module("lib.rhythm")
_transitions = importlib.import_module("lib.transitions")
_validator = importlib.import_module("lib.validator")

map_segments_to_chapters = cast(
    Callable[..., tuple[list[JsonDict], bool]],
    getattr(_mapper, "map_segments_to_chapters"),
)
select_shots_for_chapters = cast(
    Callable[..., None],
    getattr(_mapper, "select_shots_for_chapters"),
)
apply_shot_plan_to_chapters = cast(
    Callable[..., None],
    getattr(_mapper, "apply_shot_plan_to_chapters"),
)
build_narration_track = cast(
    Callable[..., list[JsonDict]],
    getattr(_layout, "build_narration_track"),
)
build_video_track = cast(
    Callable[..., list[JsonDict]],
    getattr(_layout, "build_video_track"),
)
fill_video_gaps = cast(
    Callable[..., int],
    getattr(_layout, "fill_video_gaps"),
)
clamp_clips_to_narration = cast(
    Callable[..., int],
    getattr(_layout, "clamp_clips_to_narration"),
)
clamp_source_to_narrative_end = cast(
    Callable[..., int],
    getattr(_layout, "clamp_source_to_narrative_end"),
)
split_long_clips = cast(
    Callable[..., int],
    getattr(_layout, "split_long_clips"),
)
enforce_monotonic_source = cast(
    Callable[..., int],
    getattr(_layout, "enforce_monotonic_source"),
)
apply_rhythm_adjustments = cast(
    Callable[..., tuple[list[str], bool]],
    getattr(_rhythm, "apply_rhythm_adjustments"),
)
assign_transitions = cast(
    Callable[..., JsonDict],
    getattr(_transitions, "assign_transitions"),
)
validate_edl = cast(
    Callable[..., tuple[JsonDict, list[str], bool, bool]],
    getattr(_validator, "validate_edl"),
)
compute_rhythm_metrics = cast(
    Callable[..., JsonDict],
    getattr(_validator, "compute_rhythm_metrics"),
)
compute_source_coverage_metrics = cast(
    Callable[..., JsonDict],
    getattr(_validator, "compute_source_coverage_metrics"),
)

MODULE_NAME = "11-editing-rhythm"
MODULE_VERSION = "0.1.0"
ALGO_REV = 1

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_DEGRADED = 20
EXIT_UNRECOVERABLE = 30


class EditingRhythmFailure(RuntimeError):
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

    manifest: JsonDict = {}
    manifest_path = Path(input_manifest).expanduser().resolve()
    try:
        manifest = _load_manifest(manifest_path)
        if force:
            _clean_outputs(output_dir=output_dir)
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
    except EditingRhythmFailure as exc:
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
        # Include best-effort outputs when degraded files were written — Jimi
        if exc.tier == "degradable":
            best_effort_outputs: list[JsonDict] = []
            edl_p = output_dir / "edl-timeline.json"
            rpt_p = output_dir / "rhythm-report.json"
            if edl_p.exists():
                best_effort_outputs.append(
                    {
                        "role": "edl_timeline",
                        "path": "edl-timeline.json",
                        "sha256": file_sha256(edl_p),
                        "contract": "edl-timeline.schema.json",
                    }
                )
            if rpt_p.exists():
                best_effort_outputs.append(
                    {
                        "role": "rhythm_report",
                        "path": "rhythm-report.json",
                        "sha256": file_sha256(rpt_p),
                    }
                )
            if best_effort_outputs:
                failure_result["outputs"] = best_effort_outputs
        _ = write_result(output_dir, failure_result)
        return _tier_to_exit_code(exc.tier)
    except Exception as exc:
        processing_time = time.perf_counter() - start_ts
        logger.exception("Unexpected error in %s: %s", MODULE_NAME, exc)
        failure_result = _build_failure_result(
            manifest=manifest,
            run_id=run_id,
            processing_time=processing_time,
            code="EDIT_UNEXPECTED",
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
    inputs_hash = _compute_inputs_hash(manifest)

    cut_offset_sec = _as_float(params.get("cut_offset_sec"), default=0.3)
    min_shot_duration_sec = _as_float(params.get("min_shot_duration_sec"), default=1.0)
    max_shot_duration_sec = _as_float(params.get("max_shot_duration_sec"), default=8.0)
    default_pause_sec = _as_float(params.get("default_pause_sec"), default=0.0)

    edl_path = output_dir / "edl-timeline.json"
    rhythm_report_path = output_dir / "rhythm-report.json"

    if resume and edl_path.exists() and rhythm_report_path.exists():
        existing_result = _try_resume(output_dir=output_dir, inputs_hash=inputs_hash, logger=logger)
        if existing_result is not None:
            return existing_result

    voiceover_item = _find_input(inputs, role="voiceover_timestamps")
    script_item = _find_input(inputs, role="script_segments")
    scene_index_item = _find_input(inputs, role="scene_index")
    proxy_item = _find_input(inputs, role="proxy_video")
    beat_sheet_item = _find_input(inputs, role="beat_sheet")
    shot_plan_item = _find_input(inputs, role="shot_plan")

    voiceover_path = _resolve_input_path(_as_str(voiceover_item.get("path"), default=""))
    script_path = _resolve_input_path(_as_str(script_item.get("path"), default=""))
    scene_index_path = _resolve_input_path(_as_str(scene_index_item.get("path"), default=""))
    proxy_path_resolved = _resolve_input_path(_as_str(proxy_item.get("path"), default=""))

    _ensure_input_exists(path=voiceover_path, role="voiceover_timestamps")
    _ensure_input_exists(path=script_path, role="script_segments")
    _ensure_input_exists(path=scene_index_path, role="scene_index")
    _ensure_input_exists(path=proxy_path_resolved, role="proxy_video")

    _ensure_sha_if_present(item=voiceover_item, path=voiceover_path)
    _ensure_sha_if_present(item=script_item, path=script_path)
    _ensure_sha_if_present(item=scene_index_item, path=scene_index_path)
    _ensure_sha_if_present(item=proxy_item, path=proxy_path_resolved)

    voiceover_data = _load_json_file(voiceover_path, error_code="EDIT_TIMESTAMPS_CORRUPT")
    script_data = _load_json_file(script_path, error_code="EDIT_SCRIPT_CORRUPT")
    scene_index_data = _load_json_file(scene_index_path, error_code="EDIT_SCENE_INDEX_CORRUPT")

    vo_segments = _as_inputs(voiceover_data.get("segments"))
    if not vo_segments:
        raise EditingRhythmFailure(
            code="EDIT_EMPTY_SEGMENTS",
            tier="unrecoverable",
            message="voiceover_timestamps segments is empty",
        )

    script_segments = _as_inputs(script_data.get("segments"))
    script_map: dict[str, JsonDict] = {}
    for seg in script_segments:
        sid = str(seg.get("id", ""))
        if sid:
            script_map[sid] = seg

    needs_review = False
    all_warnings: list[str] = []
    unused_fields: list[str] = []

    aligned_segments: list[JsonDict] = []
    has_segment_id = all(isinstance(s.get("id"), str) and s.get("id") for s in vo_segments)

    for i, vo_seg in enumerate(vo_segments):
        seg_id = str(vo_seg.get("id", f"seg_{i}"))
        merged: JsonDict = dict(vo_seg)

        if has_segment_id and seg_id in script_map:
            ss = script_map[seg_id]
            merged["emotion_label"] = ss.get("emotion_label", "neutral")
            merged["visual_intent"] = ss.get("visual_intent", "")
            merged["shot_hint_keywords"] = ss.get("shot_hint_keywords", [])
            merged["section"] = ss.get("section", "")
        elif not has_segment_id and i < len(script_segments):
            ss = script_segments[i]
            merged["emotion_label"] = ss.get("emotion_label", "neutral")
            merged["visual_intent"] = ss.get("visual_intent", "")
            merged["shot_hint_keywords"] = ss.get("shot_hint_keywords", [])
            merged["section"] = ss.get("section", "")
        else:
            merged["emotion_label"] = "neutral"
            merged["visual_intent"] = ""
            merged["shot_hint_keywords"] = []
            merged["section"] = ""
            all_warnings.append(f"Segment {seg_id}: no matching script segment, using neutral")

        merged["id"] = seg_id
        aligned_segments.append(merged)

    if len(vo_segments) != len(script_segments):
        needs_review = True
        all_warnings.append(
            f"Segment count mismatch: voiceover={len(vo_segments)}, script={len(script_segments)}"
        )

    proxy_path_str = _as_str(proxy_item.get("path"), default="")
    proxy_duration_sec = _probe_duration(proxy_path_resolved, logger=logger)

    narration_clip_ref = str(voiceover_data.get("audio_path", ""))
    if not narration_clip_ref:
        narration_clip_ref = _as_str(voiceover_item.get("path"), default="")

    beat_sheet_path = _resolve_input_path(_as_str(beat_sheet_item.get("path"), default=""))
    _ensure_input_exists(path=beat_sheet_path, role="beat_sheet")
    _ensure_sha_if_present(item=beat_sheet_item, path=beat_sheet_path)
    beat_sheet = _load_json_file(beat_sheet_path, error_code="EDIT_BEAT_SHEET_CORRUPT")

    chapters, ch_needs_review = map_segments_to_chapters(
        segments=aligned_segments,
        beat_sheet=beat_sheet,
        logger=logger,
    )
    if ch_needs_review:
        needs_review = True

    for seg in aligned_segments:
        seg_id = str(seg.get("id", ""))
        for ch in chapters:
            seg_ids = cast(list[str], ch.get("segment_ids", []))
            if seg_id in seg_ids:
                seg["chapter_id"] = str(ch.get("chapter_id", ""))
                break

    shot_plan_path = _resolve_input_path(_as_str(shot_plan_item.get("path"), default=""))
    _ensure_input_exists(path=shot_plan_path, role="shot_plan")
    _ensure_sha_if_present(item=shot_plan_item, path=shot_plan_path)
    shot_plan_data = _load_json_file(shot_plan_path, error_code="EDIT_SHOT_PLAN_CORRUPT")
    logger.info("Using shot_plan from %s", shot_plan_path)

    is_directive_plan = _as_str(shot_plan_data.get("planning_mode"), default="") == "directive"
    if is_directive_plan:
        narrative_end_sec = _usable_content_end_sec(scene_index_data)
    else:
        narrative_end_sec = _infer_narrative_end_sec(scene_index_data, proxy_duration_sec)
    logger.info(
        "narrative_end_sec=%.3f (directive=%s, proxy=%.3f)",
        narrative_end_sec or 0.0,
        is_directive_plan,
        proxy_duration_sec,
    )

    apply_shot_plan_to_chapters(
        chapters=chapters,
        shot_plan=shot_plan_data,
        narrative_end_sec=narrative_end_sec,
        logger=logger,
    )

    narration_clips = build_narration_track(
        segments=aligned_segments,
        narration_clip_ref=narration_clip_ref,
        logger=logger,
    )

    video_clips = build_video_track(
        chapters=chapters,
        proxy_path=proxy_path_str,
        proxy_duration_sec=proxy_duration_sec,
        cut_offset_sec=cut_offset_sec,
        logger=logger,
    )

    gaps_filled = fill_video_gaps(
        video_clips=video_clips,
        proxy_path=proxy_path_str,
        proxy_duration_sec=proxy_duration_sec,
        logger=logger,
    )
    logger.info("Filled %d video gaps before rhythm adjustments", gaps_filled)

    monotonic_fixes = enforce_monotonic_source(
        video_clips=video_clips,
        proxy_duration_sec=proxy_duration_sec,
        logger=logger,
    )
    if monotonic_fixes > 0:
        logger.info("Fixed %d source overlaps via monotonic enforcement", monotonic_fixes)

    clamp_fixes = clamp_clips_to_narration(
        video_clips=video_clips,
        narration_clips=narration_clips,
        logger=logger,
    )
    if clamp_fixes > 0:
        logger.info("Clamped %d clips to narration boundaries", clamp_fixes)

    clips_split = split_long_clips(
        video_clips=video_clips,
        max_shot_duration_sec=max_shot_duration_sec,
        proxy_duration_sec=proxy_duration_sec,
        logger=logger,
    )
    if clips_split > 0:
        logger.info("Split %d oversized clips before rhythm adjustments", clips_split)

    try:
        rhythm_warnings, rhythm_nr = apply_rhythm_adjustments(
            video_clips=video_clips,
            chapters=chapters,
            narration_clips=narration_clips,
            min_shot_duration_sec=min_shot_duration_sec,
            max_shot_duration_sec=max_shot_duration_sec,
            proxy_duration_sec=proxy_duration_sec,
            segments=aligned_segments,
            shot_plan=shot_plan_data,
            logger=logger,
        )
        all_warnings.extend(rhythm_warnings)
        if rhythm_nr:
            needs_review = True
    except ValueError as exc:
        # Best-effort EDL: write pre-adjustment data before raising — Jimi
        _write_best_effort_edl(
            edl_path=edl_path,
            rhythm_report_path=rhythm_report_path,
            video_clips=video_clips,
            narration_clips=narration_clips,
            chapters=chapters,
            aligned_segments=aligned_segments,
            all_warnings=all_warnings + [f"rhythm adjustment failed: {exc}"],
            validation_summary={},
            logger=logger,
        )
        raise EditingRhythmFailure(
            code="EDIT_VALIDATION_FAILED",
            tier="degradable",
            message=str(exc),
        ) from exc

    transition_stats = assign_transitions(
        video_clips=video_clips,
        chapters=chapters,
        narration_clips=narration_clips,
        script_segments=script_segments,
        logger=logger,
    )

    # Second monotonic enforcement after all transformations (clamp/split/rhythm)
    # to catch source overlaps reintroduced by later pipeline stages — Jimi
    monotonic_fixes_final = enforce_monotonic_source(
        video_clips=video_clips,
        proxy_duration_sec=proxy_duration_sec,
        logger=logger,
    )
    if monotonic_fixes_final > 0:
        logger.info(
            "Fixed %d source overlaps via final monotonic enforcement (post-rhythm)",
            monotonic_fixes_final,
        )

    monotonic_fixes_after_end = 0
    if narrative_end_sec is not None:
        narrative_end_fixes = clamp_source_to_narrative_end(
            video_clips=video_clips,
            narrative_end_sec=narrative_end_sec,
        )
        if narrative_end_fixes > 0:
            logger.info(
                "Clamped %d clips to narrative end %.3fs",
                narrative_end_fixes,
                narrative_end_sec,
            )
            monotonic_fixes_after_end = enforce_monotonic_source(
                video_clips=video_clips,
                proxy_duration_sec=proxy_duration_sec,
                logger=logger,
            )
            if monotonic_fixes_after_end > 0:
                logger.info(
                    "Fixed %d source overlaps after narrative-end clamp",
                    monotonic_fixes_after_end,
                )

    narration_fill_sec = _layout.fill_trailing_narration_gap(
        video_clips=video_clips,
        narration_clips=narration_clips,
        proxy_duration_sec=proxy_duration_sec,
        logger=logger,
    )

    _layout._enforce_clip_duration_bounds(video_clips)

    total_monotonic_fixes = monotonic_fixes + monotonic_fixes_final + monotonic_fixes_after_end

    max_intra_chapter_jump = _compute_max_intra_chapter_source_jump(video_clips)

    segments_total = len(aligned_segments)
    target_duration_sec = sum(_as_float(s.get("duration_sec")) for s in aligned_segments)

    max_continuous_gap_sec = _compute_max_local_source_gap(video_clips)
    source_coverage_metrics = compute_source_coverage_metrics(
        video_clips=video_clips,
        total_duration_sec=proxy_duration_sec,
        narrative_end_sec=narrative_end_sec,
    )

    validation_summary, val_warnings, val_nr, val_fatal = validate_edl(
        video_clips=video_clips,
        narration_clips=narration_clips,
        chapters=chapters,
        segments_total=segments_total,
        target_duration_sec=target_duration_sec,
        min_shot_duration_sec=min_shot_duration_sec,
        max_shot_duration_sec=max_shot_duration_sec,
        logger=logger,
    )

    _layout._enforce_clip_duration_bounds(video_clips)

    clip_durations_final = [
        _as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start"))
        for c in video_clips
        if (_as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start"))) > 0
    ]
    if clip_durations_final:
        validation_summary["min_shot_duration_sec"] = round(min(clip_durations_final), 3)
        validation_summary["max_shot_duration_sec"] = round(max(clip_durations_final), 3)

    all_warnings.extend(val_warnings)
    if val_nr:
        needs_review = True
    if val_fatal:
        # Best-effort EDL: write validated-but-fatal data before raising — Jimi
        _write_best_effort_edl(
            edl_path=edl_path,
            rhythm_report_path=rhythm_report_path,
            video_clips=video_clips,
            narration_clips=narration_clips,
            chapters=chapters,
            aligned_segments=aligned_segments,
            all_warnings=all_warnings,
            validation_summary=cast(JsonDict, validation_summary),
            logger=logger,
        )
        raise EditingRhythmFailure(
            code="EDIT_VALIDATION_FAILED",
            tier="degradable",
            message="EDL validation failed after auto-fix",
            details=cast(JsonDict, validation_summary),
        )

    chapters_timeline: list[JsonDict] = []
    for ch in chapters:
        cid = str(ch.get("chapter_id", ""))
        ch_clips = [c for c in video_clips if str(c.get("chapter_id", "")) == cid]
        if ch_clips:
            tl_start = min(_as_float(c.get("timeline_start")) for c in ch_clips)
            tl_end = max(_as_float(c.get("timeline_end")) for c in ch_clips)
        else:
            tl_start = 0.0
            tl_end = 0.0
        seg_ids = cast(list[str], ch.get("segment_ids", []))
        chapters_timeline.append(
            {
                "chapter_id": cid,
                "chapter_label": str(ch.get("chapter_label", "")),
                "timeline_start": round(tl_start, 3),
                "timeline_end": round(tl_end, 3),
                "segment_ids": seg_ids,
                "shot_count": len(ch_clips),
                "avg_shot_duration_sec": round(
                    sum(
                        _as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start"))
                        for c in ch_clips
                    )
                    / len(ch_clips),
                    3,
                )
                if ch_clips
                else 0.0,
                "emotion_arc": str(ch.get("emotion_arc", "neutral")),
            }
        )

    actual_duration = 0.0
    if video_clips:
        actual_duration = max(_as_float(c.get("timeline_end")) for c in video_clips)

    deviation_pct = (
        round(abs(actual_duration - target_duration_sec) / target_duration_sec * 100.0, 3)
        if target_duration_sec > 0
        else 0.0
    )

    edl_timeline: JsonDict = {
        "schema_version": "1.0",
        "target_duration_sec": round(target_duration_sec, 3),
        "actual_duration_sec": round(actual_duration, 3),
        "duration_deviation_pct": deviation_pct,
        "total_clips": len(video_clips),
        "total_chapters": len(chapters_timeline),
        "tracks": {
            "video": video_clips,
            "narration": narration_clips,
        },
        "chapters": chapters_timeline,
        "validation": validation_summary,
        "needs_review": bool(needs_review),
    }
    cast(JsonDict, edl_timeline["validation"]).update(source_coverage_metrics)

    rhythm_metrics = compute_rhythm_metrics(
        video_clips=video_clips,
        chapters=chapters,
        source_coverage_metrics=source_coverage_metrics,
    )
    structural_continuity = _as_dict(rhythm_metrics.get("structural_continuity"))
    rhythm_report: JsonDict = {
        "schema_version": "1.0",
        "metrics": rhythm_metrics,
        "validation": validation_summary,
        "warnings": all_warnings,
        "needs_review": bool(needs_review),
    }

    for ch_info in chapters_timeline:
        cid = str(ch_info.get("chapter_id", "?"))
        ch_clips = [c for c in video_clips if str(c.get("chapter_id", "")) == cid]
        src_min = min(_as_float(c.get("in_point")) for c in ch_clips) if ch_clips else 0.0
        src_max = max(_as_float(c.get("out_point")) for c in ch_clips) if ch_clips else 0.0
        logger.info(
            "Chapter %s: %d clips tl=[%.1f-%.1f] src=[%.1f-%.1f]",
            cid,
            len(ch_clips),
            _as_float(ch_info.get("timeline_start")),
            _as_float(ch_info.get("timeline_end")),
            src_min,
            src_max,
        )
    logger.info(
        "EDL summary: clips=%d duration=%.1fs target=%.1fs deviation=%.1f%% "
        "bridge_gap=%.1fs jump_p95=%.1fs override_pct=%.1f%%",
        len(video_clips),
        actual_duration,
        target_duration_sec,
        deviation_pct,
        _as_float(structural_continuity.get("transition_bridge_gap_sec")),
        _as_float(structural_continuity.get("source_jump_p95_sec")),
        _as_float(transition_stats.get("default_pct")),
    )

    _write_json(edl_path, edl_timeline)
    _write_json(rhythm_report_path, rhythm_report)

    edl_sha = file_sha256(edl_path)
    rhythm_sha = file_sha256(rhythm_report_path)

    return _build_success_result(
        manifest=manifest,
        run_id=run_id,
        attempt=attempt,
        inputs_hash=inputs_hash,
        outputs=[
            {
                "role": "edl_timeline",
                "path": "edl-timeline.json",
                "sha256": edl_sha,
                "contract": "edl-timeline.schema.json",
            },
            {"role": "rhythm_report", "path": "rhythm-report.json", "sha256": rhythm_sha},
        ],
        metrics={
            "total_clips": len(video_clips),
            "total_chapters": len(chapters_timeline),
            "actual_duration_sec": round(actual_duration, 3),
            "target_duration_sec": round(target_duration_sec, 3),
            "duration_deviation_pct": deviation_pct,
            "avg_shot_duration_sec": round(
                sum(
                    _as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start"))
                    for c in video_clips
                )
                / len(video_clips),
                3,
            )
            if video_clips
            else 0.0,
            "min_shot_duration_sec": _as_float(validation_summary.get("min_shot_duration_sec")),
            "max_shot_duration_sec": _as_float(validation_summary.get("max_shot_duration_sec")),
            "segments_covered": _as_int(validation_summary.get("segments_covered"), default=0),
            "segments_total": segments_total,
            "segments_coverage_pct": round(
                _as_int(validation_summary.get("segments_covered"), default=0)
                / segments_total
                * 100.0,
                2,
            )
            if segments_total > 0
            else 0.0,
            "max_continuous_gap_sec": max_continuous_gap_sec,
            "source_coverage_sec": _as_float(source_coverage_metrics.get("source_coverage_sec")),
            "source_coverage_pct": _as_float(source_coverage_metrics.get("source_coverage_pct")),
            "max_source_gap_sec": _as_float(source_coverage_metrics.get("max_source_gap_sec")),
            "leading_source_gap_sec": _as_float(
                source_coverage_metrics.get("leading_source_gap_sec")
            ),
            "trailing_source_gap_sec": _as_float(
                source_coverage_metrics.get("trailing_source_gap_sec")
            ),
            "source_end_sec": _as_float(source_coverage_metrics.get("source_end_sec")),
            "overlaps": _as_int(validation_summary.get("overlaps"), default=0),
            "source_overlaps": _as_int(validation_summary.get("source_overlaps"), default=0),
            "gaps_over_2s": _as_int(validation_summary.get("gaps_over_2s"), default=0),
            "transition_bridge_gap_sec": _as_float(
                structural_continuity.get("transition_bridge_gap_sec")
            ),
            "transition_override_pct": _as_float(transition_stats.get("default_pct")),
            "source_jump_p95_sec": _as_float(structural_continuity.get("source_jump_p95_sec")),
            "jump_outlier_count": _as_int(
                structural_continuity.get("jump_outlier_count"), default=0
            ),
            "pacing_run_length_max": _as_int(
                structural_continuity.get("pacing_run_length_max"), default=0
            ),
            "duration_variance_by_chapter_max": _as_float(
                structural_continuity.get("duration_variance_by_chapter_max")
            ),
            "keybeat_literal_alignment_rate": _as_float(
                structural_continuity.get("keybeat_literal_alignment_rate")
            ),
            "ending_sequence_closure_score": _as_float(
                structural_continuity.get("ending_sequence_closure_score")
            ),
            "narration_overflow_sec": 0.0,
            "narration_fill_applied_sec": round(narration_fill_sec, 3),
            "monotonic_override_count": total_monotonic_fixes,
            "max_intra_chapter_source_jump_sec": max_intra_chapter_jump,
            "needs_review": bool(needs_review),
            "beat_sheet_available": beat_sheet is not None,
            "unused_input_fields": unused_fields,
            "processing_time_sec": 0.0,
        },
    )


def _try_resume(
    *,
    output_dir: Path,
    inputs_hash: str,
    logger: logging.Logger,
) -> JsonDict | None:
    result_path = output_dir / "result.json"
    if not result_path.exists():
        return None
    try:
        with result_path.open("r", encoding="utf-8") as f:
            result = cast(JsonDict, json.load(f))
    except Exception:
        return None
    if str(result.get("inputs_hash", "")) != inputs_hash:
        return None
    logger.info("Resume hit: inputs_hash matched, skipping execution")
    return result


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if str(manifest.get("module_name", "")) != MODULE_NAME:
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest module_name mismatch",
            details={"expected": MODULE_NAME},
        )

    params = _as_dict(manifest.get("params"))
    cut_offset = _as_float(params.get("cut_offset_sec"), default=0.3)
    if cut_offset < 0.0 or cut_offset > 1.0:
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="params.cut_offset_sec must be in [0.0, 1.0]",
        )

    min_shot = _as_float(params.get("min_shot_duration_sec"), default=1.0)
    max_shot = _as_float(params.get("max_shot_duration_sec"), default=8.0)
    if min_shot < 0.5 or min_shot > 3.0:
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="params.min_shot_duration_sec must be in [0.5, 3.0]",
        )
    if max_shot < 3.0 or max_shot > 15.0:
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="params.max_shot_duration_sec must be in [3.0, 15.0]",
        )
    if min_shot >= max_shot:
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="min_shot_duration_sec must be < max_shot_duration_sec",
        )

    pause = _as_float(params.get("default_pause_sec"), default=0.0)
    if pause < 0.0 or pause > 2.0:
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="params.default_pause_sec must be in [0.0, 2.0]",
        )

    language = _as_str(params.get("language"), default="en")
    supported_languages = {"en", "zh"}
    if language not in supported_languages:
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Unsupported language '{language}', must be one of {sorted(supported_languages)}",
        )

    roles = {str(item.get("role", "")) for item in _as_inputs(manifest.get("inputs"))}
    required = {
        "voiceover_timestamps",
        "script_segments",
        "scene_index",
        "proxy_video",
        "beat_sheet",
        "shot_plan",
    }
    if not required.issubset(roles):
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="inputs missing required roles",
            details={"required": sorted(required), "actual": sorted(roles)},
        )


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists() or not path.is_file():
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input manifest not found",
            details={"path": str(path)},
        )
    try:
        with path.open("r", encoding="utf-8") as f:
            data = cast(object, json.load(f))
    except Exception as exc:
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input manifest is not valid JSON",
            details={"path": str(path), "error": str(exc)},
        ) from exc
    if not isinstance(data, dict):
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Input manifest must be a JSON object",
        )
    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:
        raise EditingRhythmFailure(
            code="EDIT_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest schema validation failed",
            details={"validation_error": str(exc)},
        ) from exc
    return manifest


def _load_json_file(path: Path, *, error_code: str) -> JsonDict:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = cast(object, json.load(f))
    except Exception as exc:
        raise EditingRhythmFailure(
            code=error_code,
            tier="unrecoverable",
            message=f"Failed to parse {path.name}",
            details={"path": str(path), "error": str(exc)},
        ) from exc
    if not isinstance(data, dict):
        raise EditingRhythmFailure(
            code=error_code,
            tier="unrecoverable",
            message=f"{path.name} must be a JSON object",
        )
    return cast(JsonDict, data)


def _probe_duration(path: Path, *, logger: logging.Logger) -> float:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return float(result.stdout.strip())
    except subprocess.TimeoutExpired as exc:
        raise EditingRhythmFailure(
            code="EDIT_FFPROBE_TIMEOUT",
            tier="retryable",
            message="ffprobe timed out",
            details={"path": str(path)},
        ) from exc
    except Exception as exc:
        raise EditingRhythmFailure(
            code="EDIT_PROXY_NOT_FOUND",
            tier="unrecoverable",
            message="Failed to probe proxy video duration",
            details={"path": str(path), "error": str(exc)},
        ) from exc


def _compute_inputs_hash(manifest: JsonDict) -> str:
    inputs = _as_inputs(manifest.get("inputs"))
    params = _as_dict(manifest.get("params"))
    hash_obj: JsonDict = {
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "algo_rev": ALGO_REV,
        "inputs": sorted(
            [_compute_input_fingerprint(i) for i in inputs],
            key=lambda x: (str(x.get("role", "")), str(x.get("path", ""))),
        ),
        "params": dict(
            sorted(
                ((str(k), v) for k, v in params.items()),
                key=lambda x: x[0],
            )
        ),
    }
    canonical = json.dumps(hash_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return "sha256:" + digest


def _compute_input_fingerprint(item: JsonDict) -> JsonDict:
    path_text = _as_str(item.get("path"), default="")
    sha256 = _as_str(item.get("sha256"), default="")
    if not sha256 and path_text:
        resolved_path = _resolve_input_path(path_text)
        if resolved_path.exists() and resolved_path.is_file():
            sha256 = file_sha256(resolved_path)
    return {
        "role": _as_str(item.get("role"), default=""),
        "path": path_text,
        "sha256": sha256,
    }


def _find_input(inputs: list[JsonDict], *, role: str) -> JsonDict:
    for item in inputs:
        if item.get("role") == role and isinstance(item.get("path"), str):
            return item
    raise EditingRhythmFailure(
        code="EDIT_INVALID_MANIFEST",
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
        raise EditingRhythmFailure(
            code="EDIT_FILE_NOT_FOUND",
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
        raise EditingRhythmFailure(
            code="EDIT_SHA256_MISMATCH",
            tier="unrecoverable",
            message="Input sha256 mismatch",
            details={"path": str(path), "expected": expected, "actual": actual},
        )


def _clean_outputs(*, output_dir: Path) -> None:
    for name in ("edl-timeline.json", "rhythm-report.json", "result.json"):
        target = output_dir / name
        if target.exists() and target.is_file():
            target.unlink()


def _write_best_effort_edl(
    *,
    edl_path: Path,
    rhythm_report_path: Path,
    video_clips: list[JsonDict],
    narration_clips: list[JsonDict],
    chapters: list[JsonDict],
    aligned_segments: list[JsonDict],
    all_warnings: list[str],
    validation_summary: JsonDict,
    logger: logging.Logger,
) -> None:
    target_duration_sec = sum(_as_float(s.get("duration_sec")) for s in aligned_segments)
    actual_duration = (
        max(_as_float(c.get("timeline_end")) for c in video_clips) if video_clips else 0.0
    )
    deviation_pct = (
        round(abs(actual_duration - target_duration_sec) / target_duration_sec * 100.0, 3)
        if target_duration_sec > 0
        else 0.0
    )

    chapters_timeline: list[JsonDict] = []
    for ch in chapters:
        cid = str(ch.get("chapter_id", ""))
        ch_clips = [c for c in video_clips if str(c.get("chapter_id", "")) == cid]
        if ch_clips:
            tl_start = min(_as_float(c.get("timeline_start")) for c in ch_clips)
            tl_end = max(_as_float(c.get("timeline_end")) for c in ch_clips)
        else:
            tl_start = 0.0
            tl_end = 0.0
        seg_ids = cast(list[str], ch.get("segment_ids", []))
        chapters_timeline.append(
            {
                "chapter_id": cid,
                "chapter_label": str(ch.get("chapter_label", "")),
                "timeline_start": round(tl_start, 3),
                "timeline_end": round(tl_end, 3),
                "segment_ids": seg_ids,
                "shot_count": len(ch_clips),
                "avg_shot_duration_sec": round(
                    sum(
                        _as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start"))
                        for c in ch_clips
                    )
                    / len(ch_clips),
                    3,
                )
                if ch_clips
                else 0.0,
                "emotion_arc": str(ch.get("emotion_arc", "neutral")),
            }
        )

    edl_timeline: JsonDict = {
        "schema_version": "1.0",
        "target_duration_sec": round(target_duration_sec, 3),
        "actual_duration_sec": round(actual_duration, 3),
        "duration_deviation_pct": deviation_pct,
        "total_clips": len(video_clips),
        "total_chapters": len(chapters_timeline),
        "tracks": {
            "video": video_clips,
            "narration": narration_clips,
        },
        "chapters": chapters_timeline,
        "validation": validation_summary,
        "needs_review": True,
        "degraded": True,
    }

    rhythm_report: JsonDict = {
        "schema_version": "1.0",
        "metrics": {},
        "validation": validation_summary,
        "warnings": all_warnings,
        "needs_review": True,
        "degraded": True,
    }

    try:
        _write_json(edl_path, edl_timeline)
        _write_json(rhythm_report_path, rhythm_report)
        logger.warning("Wrote best-effort EDL and rhythm-report (degraded=true)")
    except Exception:
        logger.error("Failed to write best-effort EDL artifacts")


def _build_success_result(
    *,
    manifest: JsonDict,
    run_id: str,
    attempt: int,
    inputs_hash: str,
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
            "tool_versions": {},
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
        "inputs_hash": _compute_inputs_hash(manifest) if manifest else "",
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
        raise EditingRhythmFailure(
            code="EDIT_WRITE_FAILED",
            tier="unrecoverable",
            message="Failed to write JSON artifact",
            details={"path": str(path), "error": str(exc)},
        ) from exc


def _build_logger(*, run_id: str) -> logging.Logger:
    return get_logger(MODULE_NAME)


def _read_hostname() -> str:
    try:
        import socket

        return socket.gethostname()
    except Exception:
        return "unknown"


def _compute_max_local_source_gap(video_clips: list[JsonDict]) -> float:
    if len(video_clips) < 2:
        return 0.0
    max_gap = 0.0
    ordered = sorted(video_clips, key=lambda c: _as_float(c.get("timeline_start")))
    for i in range(1, len(ordered)):
        prev = ordered[i - 1]
        curr = ordered[i]
        if str(prev.get("narration_anchor", "")) != str(curr.get("narration_anchor", "")):
            continue
        gap = _as_float(curr.get("in_point")) - _as_float(prev.get("out_point"))
        if gap > max_gap:
            max_gap = gap
    return round(max_gap, 3)


def _compute_max_intra_chapter_source_jump(video_clips: list[JsonDict]) -> float:
    if len(video_clips) < 2:
        return 0.0
    ordered = sorted(video_clips, key=lambda c: _as_float(c.get("timeline_start")))
    max_jump = 0.0
    for i in range(1, len(ordered)):
        if str(ordered[i].get("chapter_id", "")) != str(ordered[i - 1].get("chapter_id", "")):
            continue
        jump = abs(
            _as_float(ordered[i].get("in_point")) - _as_float(ordered[i - 1].get("out_point"))
        )
        if jump > max_jump:
            max_jump = jump
    return round(max_jump, 3)


def _usable_content_end_sec(scene_index_data: JsonDict) -> float | None:
    sequences = scene_index_data.get("sequences")
    if not isinstance(sequences, list):
        return None
    has_qc_field = any(isinstance(s, dict) and "usable_for_broll" in s for s in sequences)
    if not has_qc_field:
        return None
    max_end = 0.0
    for seq in sequences:
        if not isinstance(seq, dict):
            continue
        if seq.get("usable_for_broll", True) is False:
            continue
        end_sec = _as_float(seq.get("end_sec"), default=0.0)
        if end_sec > max_end:
            max_end = end_sec
    return round(max_end, 3) if max_end > 0.0 else None


def _infer_narrative_end_sec(scene_index_data: JsonDict, total_duration_sec: float) -> float | None:
    qc_end = _usable_content_end_sec(scene_index_data)
    if qc_end is not None:
        return qc_end

    sequences = scene_index_data.get("sequences")
    if not isinstance(sequences, list):
        return None

    ordered_sequences = cast(list[JsonDict], sequences)
    trailing_short_tail_seen = False
    for sequence in reversed(ordered_sequences):
        start_sec = _as_float(sequence.get("start_sec"), default=0.0)
        end_sec = _as_float(sequence.get("end_sec"), default=0.0)
        duration_sec = max(0.0, end_sec - start_sec)
        if duration_sec <= 0.0:
            continue
        if duration_sec <= 15.0 and start_sec >= total_duration_sec * 0.9:
            trailing_short_tail_seen = True
            continue
        if duration_sec >= 120.0 and start_sec >= total_duration_sec * 0.75:
            return round(start_sec, 3)
        if trailing_short_tail_seen:
            break

    return None


def _as_float(value: object, *, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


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


def _as_str(value: object, *, default: str = "") -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return default
    return str(value)


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


def _as_inputs(value: object) -> list[JsonDict]:
    if isinstance(value, list):
        return cast(list[JsonDict], value)
    return []


if __name__ == "__main__":
    import sys

    sys.exit(main())
