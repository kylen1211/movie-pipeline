from __future__ import annotations

# Author: Jimi

import logging
from typing import cast

JsonDict = dict[str, object]

_REQUIRED_CLIP_FIELDS = (
    "track_id",
    "clip_ref",
    "in_point",
    "out_point",
    "timeline_start",
    "timeline_end",
    "transition",
    "narration_anchor",
    "chapter_id",
    "volume_db",
)
_VALID_TRANSITIONS = frozenset({"cut", "dissolve", "fade_in", "fade_out"})


def validate_edl(
    *,
    video_clips: list[JsonDict],
    narration_clips: list[JsonDict],
    chapters: list[JsonDict],
    segments_total: int,
    target_duration_sec: float,
    min_shot_duration_sec: float,
    max_shot_duration_sec: float,
    logger: logging.Logger,
) -> tuple[JsonDict, list[str], bool, bool]:
    """Validate EDL and auto-fix issues. Returns (summary, warnings, needs_review, fatal)."""
    warnings: list[str] = []
    needs_review = False
    fatal = False

    _fix_invalid_clips(video_clips, warnings, logger)
    _fix_invalid_clips(narration_clips, warnings, logger)

    _fix_transition_enums(video_clips, warnings, logger)
    _fix_transition_enums(narration_clips, warnings, logger)

    chapter_ids = {str(ch.get("chapter_id", "")) for ch in chapters}
    _fix_chapter_refs(video_clips, chapter_ids, chapters, warnings, logger)

    narration_clips.sort(key=lambda c: _as_float(c.get("timeline_start")))

    video_clips.sort(key=lambda c: _as_float(c.get("timeline_start")))

    overlaps_before = _count_overlaps(video_clips)
    if overlaps_before > 0:
        _fix_overlaps(video_clips)
        logger.warning("Fixed %d video track overlaps", overlaps_before)

    overlaps_after = _count_overlaps(video_clips)
    if overlaps_after > 0:
        fatal = True
        warnings.append(f"Video track still has {overlaps_after} overlaps after fix")

    _fix_large_gaps(video_clips, warnings, logger)

    source_overlaps = _count_source_overlaps(video_clips)
    if source_overlaps > 0:
        fatal = True
        warnings.append(
            f"Video track has {source_overlaps} source-range overlaps (in_point/out_point)"
        )

    gaps_over_2s = _count_large_gaps(video_clips, threshold=2.0)
    if gaps_over_2s > 0:
        warnings.append(f"Video track has {gaps_over_2s} gaps > 2.0s")

    narration_anchors = {str(c.get("narration_anchor", "")) for c in narration_clips}
    all_anchors = {str(c.get("narration_anchor", "")) for c in video_clips}
    segments_covered = len(narration_anchors)
    if segments_covered < segments_total:
        needs_review = True
        warnings.append(f"Segment coverage: {segments_covered}/{segments_total}")

    _fix_shot_durations(
        video_clips,
        min_dur=min_shot_duration_sec * 0.5,
        max_dur=max_shot_duration_sec * 1.5,
        warnings=warnings,
        logger=logger,
    )

    actual_duration = 0.0
    if video_clips:
        actual_duration = max(_as_float(c.get("timeline_end")) for c in video_clips)

    deviation_pct = 0.0
    if target_duration_sec > 0:
        deviation_pct = round(
            abs(actual_duration - target_duration_sec) / target_duration_sec * 100.0, 3
        )

    if deviation_pct > 50.0:
        fatal = True
        warnings.append(f"Duration deviation {deviation_pct:.1f}% > 50%, fatal")
    elif deviation_pct > 30.0:
        needs_review = True
        warnings.append(f"Duration deviation {deviation_pct:.1f}% > 30%")

    clip_durations = [
        _as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start"))
        for c in video_clips
        if (_as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start"))) > 0
    ]
    min_actual = round(min(clip_durations), 3) if clip_durations else 0.0
    max_actual = round(max(clip_durations), 3) if clip_durations else 0.0

    coverage_pct = (
        round(segments_covered / segments_total * 100.0, 3) if segments_total > 0 else 0.0
    )

    summary: JsonDict = {
        "overlaps": overlaps_after,
        "source_overlaps": source_overlaps,
        "gaps_over_2s": gaps_over_2s,
        "segments_covered": segments_covered,
        "segments_total": segments_total,
        "coverage_pct": coverage_pct,
        "duration_deviation_pct": deviation_pct,
        "min_shot_duration_sec": min_actual,
        "max_shot_duration_sec": max_actual,
    }

    return summary, warnings, needs_review, fatal


def compute_rhythm_metrics(
    *,
    video_clips: list[JsonDict],
    chapters: list[JsonDict],
    source_coverage_metrics: JsonDict | None = None,
) -> JsonDict:
    """Compute per-chapter rhythm quality metrics."""
    chapter_clips: dict[str, list[float]] = {}
    for clip in video_clips:
        cid = str(clip.get("chapter_id", ""))
        dur = _as_float(clip.get("timeline_end")) - _as_float(clip.get("timeline_start"))
        if dur > 0:
            if cid not in chapter_clips:
                chapter_clips[cid] = []
            chapter_clips[cid].append(dur)

    per_chapter: list[JsonDict] = []
    avg_durations: list[float] = []
    for ch in chapters:
        cid = str(ch.get("chapter_id", ""))
        durations = chapter_clips.get(cid, [])
        shot_count = len(durations)
        avg_dur = round(sum(durations) / shot_count, 3) if shot_count > 0 else 0.0
        avg_durations.append(avg_dur)
        per_chapter.append(
            {
                "chapter_id": cid,
                "shot_count": shot_count,
                "avg_shot_duration_sec": avg_dur,
            }
        )

    all_durations = [
        _as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start"))
        for c in video_clips
        if (_as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start"))) > 0
    ]
    global_avg = round(sum(all_durations) / len(all_durations), 3) if all_durations else 0.0

    variation_rate = 0.0
    if len(avg_durations) >= 2:
        diffs = [abs(avg_durations[i] - avg_durations[i - 1]) for i in range(1, len(avg_durations))]
        variation_rate = round(sum(diffs) / len(diffs), 3)

    max_consecutive = _max_consecutive_same_duration(all_durations, tolerance=0.5)
    structural_continuity = _compute_structural_continuity_metrics(
        video_clips=video_clips,
        chapters=chapters,
        source_coverage_metrics=source_coverage_metrics or {},
    )

    return {
        "per_chapter": per_chapter,
        "global_avg_shot_duration_sec": global_avg,
        "rhythm_variation_rate": variation_rate,
        "max_consecutive_same_duration": max_consecutive,
        "structural_continuity": structural_continuity,
    }


def _compute_structural_continuity_metrics(
    *,
    video_clips: list[JsonDict],
    chapters: list[JsonDict],
    source_coverage_metrics: JsonDict,
) -> JsonDict:
    ordered_clips = sorted(video_clips, key=lambda clip: _as_float(clip.get("timeline_start")))
    source_jumps = _compute_source_jumps(ordered_clips)
    chapter_boundaries = _compute_chapter_boundary_metrics(ordered_clips)
    chapter_variance = _compute_duration_variance_by_chapter(ordered_clips, chapters)
    keybeat_alignment = _compute_keybeat_literal_alignment(chapters)

    transition_bridge_gap_sec = 0.0
    if chapter_boundaries:
        transition_bridge_gap_sec = round(
            max(_as_float(item.get("source_jump_sec")) for item in chapter_boundaries),
            3,
        )

    source_jump_p95_sec = _robust_source_jump_percentile(source_jumps)
    jump_outlier_count = sum(1 for jump in source_jumps if jump > 45.0)
    pacing_run_length_max = _max_continuous_pacing_run_length(
        ordered_clips=ordered_clips,
        tolerance=0.35,
        jump_reset_sec=12.0,
    )
    duration_variance_by_chapter_max = 0.0
    if chapter_variance:
        duration_variance_by_chapter_max = round(
            max(_as_float(item.get("variance_sec")) for item in chapter_variance),
            3,
        )

    ending_sequence_closure_score = _compute_ending_sequence_closure_score(
        ordered_clips=ordered_clips,
        chapters=chapters,
        source_coverage_metrics=source_coverage_metrics,
        source_jump_p95_sec=source_jump_p95_sec,
    )

    return {
        "transition_bridge_gap_sec": transition_bridge_gap_sec,
        "source_jump_p95_sec": source_jump_p95_sec,
        "jump_outlier_count": jump_outlier_count,
        "pacing_run_length_max": pacing_run_length_max,
        "duration_variance_by_chapter": chapter_variance,
        "duration_variance_by_chapter_max": duration_variance_by_chapter_max,
        "keybeat_literal_alignment_rate": keybeat_alignment,
        "ending_sequence_closure_score": ending_sequence_closure_score,
        "chapter_boundaries": chapter_boundaries,
    }


def _compute_source_jumps(ordered_clips: list[JsonDict]) -> list[float]:
    jumps: list[float] = []
    for idx in range(1, len(ordered_clips)):
        prev_out = _as_float(ordered_clips[idx - 1].get("out_point"))
        cur_in = _as_float(ordered_clips[idx].get("in_point"))
        jumps.append(round(abs(cur_in - prev_out), 3))
    return jumps


def _compute_chapter_boundary_metrics(ordered_clips: list[JsonDict]) -> list[JsonDict]:
    boundaries: list[JsonDict] = []
    for idx in range(1, len(ordered_clips)):
        prev_clip = ordered_clips[idx - 1]
        cur_clip = ordered_clips[idx]
        prev_chapter = str(prev_clip.get("chapter_id", ""))
        cur_chapter = str(cur_clip.get("chapter_id", ""))
        if not prev_chapter or not cur_chapter or prev_chapter == cur_chapter:
            continue
        transition = cur_clip.get("transition")
        transition_type = "cut"
        if isinstance(transition, dict):
            transition_type = str(transition.get("type", "cut"))
        source_jump_sec = round(
            abs(_as_float(cur_clip.get("in_point")) - _as_float(prev_clip.get("out_point"))),
            3,
        )
        timeline_gap_sec = round(
            max(
                0.0,
                _as_float(cur_clip.get("timeline_start"))
                - _as_float(prev_clip.get("timeline_end")),
            ),
            3,
        )
        boundaries.append(
            {
                "from_chapter_id": prev_chapter,
                "to_chapter_id": cur_chapter,
                "transition_type": transition_type,
                "source_jump_sec": source_jump_sec,
                "timeline_gap_sec": timeline_gap_sec,
            }
        )
    return boundaries


def _compute_duration_variance_by_chapter(
    ordered_clips: list[JsonDict],
    chapters: list[JsonDict],
) -> list[JsonDict]:
    chapter_durations: dict[str, list[float]] = {}
    for clip in ordered_clips:
        chapter_id = str(clip.get("chapter_id", ""))
        duration = _as_float(clip.get("timeline_end")) - _as_float(clip.get("timeline_start"))
        if chapter_id and duration > 0:
            chapter_durations.setdefault(chapter_id, []).append(duration)

    result: list[JsonDict] = []
    for chapter in chapters:
        chapter_id = str(chapter.get("chapter_id", ""))
        durations = chapter_durations.get(chapter_id, [])
        variance = 0.0
        if len(durations) >= 2:
            mean = sum(durations) / len(durations)
            variance = sum((duration - mean) ** 2 for duration in durations) / len(durations)
        result.append(
            {
                "chapter_id": chapter_id,
                "shot_count": len(durations),
                "variance_sec": round(variance, 3),
            }
        )
    return result


def _compute_keybeat_literal_alignment(chapters: list[JsonDict]) -> float:
    total_keybeats = 0
    literal_aligned = 0
    for chapter in chapters:
        segment_ids = cast(list[str], chapter.get("segment_ids", []))
        if not segment_ids:
            continue
        segment_shots_map = chapter.get("segment_shots_map")
        if not isinstance(segment_shots_map, dict):
            continue
        candidate_segment_ids = list(dict.fromkeys([segment_ids[0], segment_ids[-1]]))
        for segment_id in candidate_segment_ids:
            raw_shots = segment_shots_map.get(segment_id)
            if not isinstance(raw_shots, list):
                continue
            total_keybeats += 1
            if any(_is_literal_aligned_shot(shot) for shot in cast(list[JsonDict], raw_shots)):
                literal_aligned += 1
    if total_keybeats == 0:
        return 0.0
    return round(literal_aligned / total_keybeats * 100.0, 3)


def _is_literal_aligned_shot(shot: JsonDict) -> bool:
    if bool(shot.get("sentence_aligned")):
        return True
    route = str(shot.get("route", "")).strip()
    return route == "subtitle_anchor"


def _compute_ending_sequence_closure_score(
    *,
    ordered_clips: list[JsonDict],
    chapters: list[JsonDict],
    source_coverage_metrics: JsonDict,
    source_jump_p95_sec: float,
) -> float:
    if not ordered_clips or not chapters:
        return 0.0

    last_chapter = chapters[-1]
    last_chapter_id = str(last_chapter.get("chapter_id", ""))
    ending_clips = [
        clip for clip in ordered_clips if str(clip.get("chapter_id", "")) == last_chapter_id
    ]
    if not ending_clips:
        return 0.0

    trailing_gap_sec = _as_float(source_coverage_metrics.get("trailing_source_gap_sec"))
    last_transition = ending_clips[-1].get("transition")
    last_transition_type = "cut"
    if isinstance(last_transition, dict):
        last_transition_type = str(last_transition.get("type", "cut"))

    ending_jumps = _compute_source_jumps(ending_clips)
    ending_jump_p95_sec = _percentile(ending_jumps, 95.0)

    score = 0.0
    if trailing_gap_sec <= 5.0:
        score += 0.4
    elif trailing_gap_sec <= 12.0:
        score += 0.28
    elif trailing_gap_sec <= 20.0:
        score += 0.18
    elif trailing_gap_sec <= 15.0:
        score += 0.25
    elif trailing_gap_sec <= 30.0:
        score += 0.1

    if len(ending_clips) >= 6:
        score += 0.25
    elif len(ending_clips) >= 3:
        score += 0.2
    elif len(ending_clips) >= 2:
        score += 0.1

    if last_transition_type == "fade_out":
        score += 0.2
    elif last_transition_type in {"dissolve", "fade_in"}:
        score += 0.1

    if ending_jump_p95_sec <= 12.0:
        score += 0.2
    elif ending_jump_p95_sec <= 25.0:
        score += 0.15
    elif ending_jump_p95_sec <= 35.0:
        score += 0.08

    if source_jump_p95_sec <= 15.0:
        score += 0.2
    elif source_jump_p95_sec <= 30.0:
        score += 0.1

    return round(min(score, 1.0), 3)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    rank = (len(ordered) - 1) * (pct / 100.0)
    lower = int(rank)
    upper = min(lower + 1, len(ordered) - 1)
    weight = rank - lower
    result = ordered[lower] + (ordered[upper] - ordered[lower]) * weight
    return round(result, 3)


def compute_source_coverage_metrics(
    *,
    video_clips: list[JsonDict],
    total_duration_sec: float,
    narrative_end_sec: float | None = None,
) -> JsonDict:
    effective_total_duration_sec = total_duration_sec
    if narrative_end_sec is not None and 0.0 < narrative_end_sec < total_duration_sec:
        effective_total_duration_sec = narrative_end_sec

    if not video_clips or effective_total_duration_sec <= 0:
        return {
            "source_coverage_sec": 0.0,
            "source_coverage_pct": 0.0,
            "max_source_gap_sec": 0.0,
            "leading_source_gap_sec": 0.0,
            "trailing_source_gap_sec": 0.0,
            "source_end_sec": 0.0,
            "effective_total_duration_sec": round(effective_total_duration_sec, 3),
        }

    intervals: list[tuple[float, float]] = []
    for clip in video_clips:
        start = max(0.0, _as_float(clip.get("in_point")))
        end = min(effective_total_duration_sec, _as_float(clip.get("out_point")))
        if end > start:
            intervals.append((start, end))

    if not intervals:
        return {
            "source_coverage_sec": 0.0,
            "source_coverage_pct": 0.0,
            "max_source_gap_sec": round(effective_total_duration_sec, 3),
            "leading_source_gap_sec": round(effective_total_duration_sec, 3),
            "trailing_source_gap_sec": 0.0,
            "source_end_sec": 0.0,
            "effective_total_duration_sec": round(effective_total_duration_sec, 3),
        }

    intervals.sort(key=lambda item: item[0])
    merged: list[list[float]] = []
    for start, end in intervals:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)

    coverage_sec = sum(end - start for start, end in merged)
    leading_gap_sec = merged[0][0]
    trailing_gap_sec = max(0.0, effective_total_duration_sec - merged[-1][1])
    max_gap_sec = max(leading_gap_sec, trailing_gap_sec)

    for idx in range(1, len(merged)):
        gap_sec = merged[idx][0] - merged[idx - 1][1]
        if gap_sec > max_gap_sec:
            max_gap_sec = gap_sec

    return {
        "source_coverage_sec": round(coverage_sec, 3),
        "source_coverage_pct": round(coverage_sec / effective_total_duration_sec * 100.0, 3),
        "max_source_gap_sec": round(max_gap_sec, 3),
        "leading_source_gap_sec": round(leading_gap_sec, 3),
        "trailing_source_gap_sec": round(trailing_gap_sec, 3),
        "source_end_sec": round(merged[-1][1], 3),
        "effective_total_duration_sec": round(effective_total_duration_sec, 3),
    }


def _fix_invalid_clips(
    clips: list[JsonDict],
    warnings: list[str],
    logger: logging.Logger,
) -> None:
    to_remove: list[int] = []
    for i, clip in enumerate(clips):
        in_pt = _as_float(clip.get("in_point"))
        out_pt = _as_float(clip.get("out_point"))
        if in_pt >= out_pt:
            to_remove.append(i)
            warnings.append(f"Removed clip {i}: in_point >= out_point")
            logger.warning("Removing clip %d: in_point(%.3f) >= out_point(%.3f)", i, in_pt, out_pt)

    for idx in reversed(to_remove):
        clips.pop(idx)


def _fix_transition_enums(
    clips: list[JsonDict],
    warnings: list[str],
    logger: logging.Logger,
) -> None:
    for clip in clips:
        transition = clip.get("transition")
        if not isinstance(transition, dict):
            clip["transition"] = {"type": "cut", "duration": 0.0}
            continue
        t_type = str(transition.get("type", "cut"))
        if t_type not in _VALID_TRANSITIONS:
            transition["type"] = "cut"
            warnings.append(f"Invalid transition type '{t_type}' degraded to cut")
        t_dur = _as_float(transition.get("duration"))
        if t_dur < 0:
            transition["duration"] = 0.0


def _fix_chapter_refs(
    clips: list[JsonDict],
    chapter_ids: set[str],
    chapters: list[JsonDict],
    warnings: list[str],
    logger: logging.Logger,
) -> None:
    if not chapter_ids or not chapters:
        return
    default_chapter = str(chapters[0].get("chapter_id", ""))
    for clip in clips:
        cid = str(clip.get("chapter_id", ""))
        if cid not in chapter_ids:
            clip["chapter_id"] = default_chapter
            warnings.append(f"Fixed invalid chapter_id '{cid}' -> '{default_chapter}'")


def _count_overlaps(clips: list[JsonDict]) -> int:
    count = 0
    for i in range(1, len(clips)):
        prev_end = _as_float(clips[i - 1].get("timeline_end"))
        cur_start = _as_float(clips[i].get("timeline_start"))
        if cur_start < prev_end - 0.001:
            count += 1
    return count


def _fix_overlaps(clips: list[JsonDict]) -> None:
    for i in range(1, len(clips)):
        prev_end = _as_float(clips[i - 1].get("timeline_end"))
        cur_start = _as_float(clips[i].get("timeline_start"))
        if cur_start < prev_end - 0.001:
            dur = _as_float(clips[i].get("timeline_end")) - cur_start
            clips[i]["timeline_start"] = round(prev_end, 3)
            clips[i]["timeline_end"] = round(prev_end + dur, 3)


def _count_source_overlaps(clips: list[JsonDict]) -> int:
    count = 0
    for i in range(1, len(clips)):
        if str(clips[i - 1].get("narration_anchor", "")) != str(
            clips[i].get("narration_anchor", "")
        ):
            continue
        prev_out = _as_float(clips[i - 1].get("out_point"))
        cur_in = _as_float(clips[i].get("in_point"))
        if cur_in < prev_out - 0.01:
            count += 1
    return count


def _count_large_gaps(clips: list[JsonDict], *, threshold: float) -> int:
    count = 0
    for i in range(1, len(clips)):
        prev_end = _as_float(clips[i - 1].get("timeline_end"))
        cur_start = _as_float(clips[i].get("timeline_start"))
        if cur_start - prev_end > threshold:
            count += 1
    return count


def _fix_large_gaps(
    clips: list[JsonDict],
    warnings: list[str],
    logger: logging.Logger,
) -> None:
    for i in range(1, len(clips)):
        prev = clips[i - 1]
        curr = clips[i]
        prev_end = _as_float(prev.get("timeline_end"))
        cur_start = _as_float(curr.get("timeline_start"))
        gap = cur_start - prev_end
        if gap <= 0.001:
            continue
        prev["timeline_end"] = round(cur_start, 3)
        prev["out_point"] = round(_as_float(prev.get("out_point")) + gap, 3)
        warnings.append(f"Filled timeline gap before clip {i}")
        logger.info("Filled validator timeline gap %.3fs before clip %d", gap, i)


def _fix_shot_durations(
    clips: list[JsonDict],
    *,
    min_dur: float,
    max_dur: float,
    warnings: list[str],
    logger: logging.Logger,
) -> None:
    i = 0
    while i < len(clips):
        dur = _as_float(clips[i].get("timeline_end")) - _as_float(clips[i].get("timeline_start"))
        if dur < min_dur and i + 1 < len(clips):
            next_clip = clips[i + 1]
            clips[i]["timeline_end"] = next_clip.get("timeline_end")
            clips[i]["out_point"] = next_clip.get("out_point")
            clips.pop(i + 1)
            warnings.append(f"Merged short clip at index {i}")
            continue
        if dur > max_dur:
            mid = _as_float(clips[i].get("timeline_start")) + dur / 2
            mid_source = _as_float(clips[i].get("in_point")) + dur / 2
            original_end = _as_float(clips[i].get("timeline_end"))
            original_out = _as_float(clips[i].get("out_point"))
            clips[i]["timeline_end"] = round(mid, 3)
            clips[i]["out_point"] = round(mid_source, 3)
            new_clip: JsonDict = {
                "track_id": clips[i].get("track_id"),
                "clip_ref": clips[i].get("clip_ref"),
                "in_point": round(mid_source, 3),
                "out_point": round(original_out, 3),
                "timeline_start": round(mid, 3),
                "timeline_end": round(original_end, 3),
                "transition": {"type": "cut", "duration": 0.0},
                "narration_anchor": clips[i].get("narration_anchor"),
                "chapter_id": clips[i].get("chapter_id"),
                "volume_db": clips[i].get("volume_db"),
            }
            clips.insert(i + 1, new_clip)
            warnings.append(f"Split long clip at index {i}")
            continue
        i += 1


def _max_consecutive_same_duration(
    durations: list[float],
    tolerance: float,
) -> int:
    if not durations:
        return 0
    max_run = 1
    current_run = 1
    for i in range(1, len(durations)):
        if abs(durations[i] - durations[i - 1]) < tolerance:
            current_run += 1
            max_run = max(max_run, current_run)
        else:
            current_run = 1
    return max_run


def _robust_source_jump_percentile(source_jumps: list[float]) -> float:
    if not source_jumps:
        return 0.0
    if len(source_jumps) < 8:
        return _percentile(source_jumps, 95.0)

    ordered = sorted(source_jumps)
    median = _percentile(ordered, 50.0)
    trimmed = list(ordered)
    largest = ordered[-1]
    if largest > 45.0 and largest > max(18.0, median * 1.75):
        trimmed = ordered[:-1]
    return _percentile(trimmed, 95.0)


def _max_continuous_pacing_run_length(
    *,
    ordered_clips: list[JsonDict],
    tolerance: float,
    jump_reset_sec: float,
) -> int:
    durations = [
        _as_float(clip.get("timeline_end")) - _as_float(clip.get("timeline_start"))
        for clip in ordered_clips
    ]
    max_run = 0
    current_run = 0
    prev_duration = 0.0
    prev_out = 0.0
    run_min = 0.0
    run_max = 0.0

    for idx, (clip, duration) in enumerate(zip(ordered_clips, durations, strict=False)):
        if duration <= 0.0:
            current_run = 0
            continue
        if idx == 0:
            current_run = 1
            max_run = 1
            prev_duration = duration
            prev_out = _as_float(clip.get("out_point"))
            run_min = duration
            run_max = duration
            continue

        cur_in = _as_float(clip.get("in_point"))
        source_jump = abs(cur_in - prev_out)
        dynamic_tolerance = max(0.16, min(tolerance, min(prev_duration, duration) * 0.07))
        band_limit = max(0.3, ((run_min + run_max) / 2.0) * 0.08)
        if source_jump > jump_reset_sec:
            current_run = 1
            run_min = duration
            run_max = duration
        elif abs(duration - prev_duration) <= dynamic_tolerance:
            next_min = min(run_min, duration)
            next_max = max(run_max, duration)
            if next_max - next_min <= band_limit:
                current_run += 1
                run_min = next_min
                run_max = next_max
            else:
                current_run = 1
                run_min = duration
                run_max = duration
        else:
            current_run = 1
            run_min = duration
            run_max = duration

        max_run = max(max_run, current_run)
        prev_duration = duration
        prev_out = _as_float(clip.get("out_point"))

    return max_run


def _as_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0
