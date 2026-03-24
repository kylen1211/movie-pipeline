from __future__ import annotations

import logging
from typing import cast

from .anchor import ShotCandidate, extract_keywords  # noqa: F401 — ShotCandidate used throughout
from .fallback import distribute_by_timeline
from .validator import validate_plan

JsonDict = dict[str, object]

# Narrative function weights for compression sampling.
# Higher weight → more likely to be selected when compressing.
# Keep weights light — this is a tie-breaker, not a ranking system. — Jimi
_NARRATIVE_WEIGHTS: dict[str, float] = {
    "key_event": 1.5,
    "escalation": 1.3,
    "conflict": 1.3,
    "climax": 1.5,
    "setup": 1.0,
    "resolution": 1.0,
    "transition": 0.7,
}


def create_shot_plan(
    script_segments: list[JsonDict],
    scene_index: JsonDict,
    params: JsonDict,
    logger: logging.Logger,
    *,
    voiceover_timestamps: list[JsonDict] | None = None,
) -> JsonDict:
    coverage_threshold = _as_float(params.get("coverage_threshold"), default=0.95)
    target_cuts_per_min = _as_float(params.get("target_cuts_per_min"), default=8.0)

    sequences = _as_list_of_dicts(scene_index.get("sequences"))
    for seq in sequences:
        trim = _as_float(seq.get("trim_head_sec"), default=0.0)
        if trim > 0:
            old_start = _as_float(seq.get("start_sec"), default=0.0)
            new_start = round(old_start + trim, 3)
            seq["start_sec"] = new_start
            seq["duration_sec"] = round(_as_float(seq.get("end_sec"), default=0.0) - new_start, 3)
            for shot in _as_list_of_dicts(seq.get("shots")):
                shot_start = _as_float(shot.get("start_sec"), default=0.0)
                if shot_start < new_start:
                    shot["start_sec"] = new_start
            logger.info(
                "Applied trim_head_sec=%.1fs to %s: start %.1f->%.1f",
                trim,
                str(seq.get("id", "")),
                old_start,
                new_start,
            )
    total_duration_sec = _compute_total_duration(sequences)
    blocked_count = sum(1 for s in sequences if s.get("usable_for_broll", True) is False)
    raw_end = max((_as_float(s.get("end_sec"), default=0.0) for s in sequences), default=0.0)
    logger.info(
        "source boundary: usable_end=%.2fs raw_end=%.2fs blocked=%d/%d",
        total_duration_sec,
        raw_end,
        blocked_count,
        len(sequences),
    )

    seq_map: dict[str, JsonDict] = {}
    for seq in sequences:
        sid = _as_str(seq.get("id"), default="")
        if sid:
            seq_map[sid] = seq

    has_directives = any(
        _as_list_of_dicts(segment.get("planned_shots")) for segment in script_segments
    )
    if has_directives:
        assignments = _validate_and_refine_from_directives(
            script_segments=script_segments,
            sequences=sequences,
            seq_map=seq_map,
            voiceover_timestamps=voiceover_timestamps,
            target_cuts_per_min=target_cuts_per_min,
            logger=logger,
        )
    else:
        used_shots: dict[str, int] = {}
        assignments = []
        for index, segment in enumerate(script_segments):
            segment_id = str(segment.get("id", f"seg_{index + 1:03d}"))
            seq_id_range = _as_str_list(segment.get("sequence_id_range"))
            if seq_id_range:
                selected = _plan_segment_by_timeline(
                    segment=segment,
                    seq_map=seq_map,
                    target_cuts_per_min=target_cuts_per_min,
                    used_shots=used_shots,
                    logger=logger,
                )
            else:
                logger.warning(
                    "segment %s: no sequence_id_range, using timeline fallback",
                    segment_id,
                )
                scoped_total = _compute_total_duration(sequences)
                fallback = distribute_by_timeline(
                    segment_index=index,
                    total_segments=max(1, len(script_segments)),
                    sequences=sequences,
                    total_duration_sec=scoped_total,
                )
                selected = sorted(fallback, key=lambda c: (c.in_point, c.out_point, c.shot_id))

            for candidate in selected:
                used_shots[candidate.shot_id] = used_shots.get(candidate.shot_id, 0) + 1
            assignments.append(
                {
                    "segment_id": segment_id,
                    "segment_index": _as_int(segment.get("index"), default=index),
                    "coverage": len(selected) > 0,
                    "shots": [candidate.to_dict() for candidate in selected],
                }
            )

    plan: JsonDict = {
        "schema_version": "2.0",
        "module_version": "0.1.0",
        "total_segments": len(script_segments),
        "total_shots_assigned": 0,
        "coverage_pct": 0.0,
        "avg_confidence": 0.0,
        "route_breakdown": {"verified_direct": 0, "fallback_substitution": 0},
        "assignments": assignments,
    }

    metrics, is_degraded = validate_plan(plan, coverage_threshold, total_duration_sec)
    plan["total_shots_assigned"] = metrics["total_shots_assigned"]
    plan["coverage_pct"] = metrics["coverage_pct"]
    plan["avg_confidence"] = metrics["avg_confidence"]
    plan["key_beat_candidate_segments"] = metrics["key_beat_candidate_segments"]
    plan["key_beat_candidate_coverage_pct"] = metrics["key_beat_candidate_coverage_pct"]
    plan["bridge_candidate_count"] = metrics["bridge_candidate_count"]
    plan["bridge_candidate_density"] = metrics["bridge_candidate_density"]
    plan["literal_candidate_segments"] = metrics["literal_candidate_segments"]
    plan["literal_candidate_coverage_pct"] = metrics["literal_candidate_coverage_pct"]
    plan["route_breakdown"] = metrics["route_breakdown"]
    plan["fallback_pct"] = metrics["fallback_pct"]
    plan["reuse_count"] = metrics["reuse_count"]
    plan["source_span_sec"] = metrics["source_span_sec"]
    plan["source_span_pct"] = metrics["source_span_pct"]
    plan["source_coverage_sec"] = metrics["source_coverage_sec"]
    plan["source_coverage_pct"] = metrics["source_coverage_pct"]
    plan["max_source_gap_sec"] = metrics["max_source_gap_sec"]
    plan["source_end_gap_sec"] = metrics["source_end_gap_sec"]
    plan["source_end_sec"] = metrics["source_end_sec"]
    plan["unique_window_count"] = metrics["unique_window_count"]
    plan["unique_window_ratio"] = metrics["unique_window_ratio"]
    plan["min_inter_shot_gap_sec"] = metrics["min_inter_shot_gap_sec"]
    plan["per_segment_min_source_coverage"] = metrics["per_segment_min_source_coverage"]
    plan["source_verified_pct"] = metrics["source_verified_pct"]
    plan["fallback_applied_count"] = metrics["fallback_applied_count"]
    # Explicit planning mode flag: "directive" when Module 08 provides planned_shots,
    # "heuristic" when falling back to timeline-distributed selection. — Jimi
    plan["planning_mode"] = "directive" if has_directives else "heuristic"
    plan["degraded"] = is_degraded
    return plan


def _validate_and_refine_from_directives(
    *,
    script_segments: list[JsonDict],
    sequences: list[JsonDict],
    seq_map: dict[str, JsonDict],
    voiceover_timestamps: list[JsonDict] | None = None,
    target_cuts_per_min: float,
    logger: logging.Logger,
) -> list[JsonDict]:
    timestamp_map = _voiceover_duration_by_segment(voiceover_timestamps or [])
    used_shots: dict[str, int] = {}
    used_sequence_ids: set[str] = set()
    shot_counter = 1
    assignments: list[JsonDict] = []

    for index, segment in enumerate(script_segments):
        segment_id = _as_str(segment.get("id"), default=f"seg_{index + 1:03d}")
        planned_shots = _as_list_of_dicts(segment.get("planned_shots"))

        if not planned_shots:
            fallback_selected = _plan_segment_by_timeline(
                segment=segment,
                seq_map=seq_map,
                target_cuts_per_min=target_cuts_per_min,
                used_shots=used_shots,
                logger=logger,
            )
            migrated: list[JsonDict] = []
            for candidate in fallback_selected:
                duration = max(0.0, candidate.out_point - candidate.in_point)
                converted = ShotCandidate(
                    shot_id=f"shot_{shot_counter:04d}",
                    sequence_id=candidate.sequence_id,
                    in_point=candidate.in_point,
                    out_point=candidate.out_point,
                    confidence=candidate.confidence,
                    route="fallback_substitution",
                    match_details=dict(candidate.match_details)
                    if candidate.match_details
                    else {"reason": "timeline_fallback_segment"},
                    fallback_type="timeline_uniform",
                    original_sequence_id=candidate.original_sequence_id or candidate.sequence_id,
                    target_duration_sec=duration,
                    source_verified=False,
                    fallback_applied=True,
                )
                shot_counter += 1
                migrated.append(converted.to_dict())
                used_shots[converted.shot_id] = 1
                if converted.sequence_id:
                    used_sequence_ids.add(converted.sequence_id)

            assignments.append(
                {
                    "segment_id": segment_id,
                    "segment_index": _as_int(segment.get("index"), default=index),
                    "coverage": len(migrated) > 0,
                    "shots": migrated,
                }
            )
            continue

        segment_duration = timestamp_map.get(segment_id, _estimate_segment_duration(segment))
        target_durations = _split_target_duration_by_priority(
            total_duration_sec=max(0.0, segment_duration),
            planned_shots=planned_shots,
        )
        segment_window = _segment_time_range(segment=segment, sequences=sequences)
        segment_mid = _range_midpoint(segment_window) if segment_window else 0.0

        segment_shots: list[JsonDict] = []
        for directive_index, directive in enumerate(planned_shots):
            requested_sequence_id = _as_str(directive.get("sequence_id"), default="")
            requested_sequence = seq_map.get(requested_sequence_id)
            requested_duration = _sequence_duration(requested_sequence)

            seq_usable = (
                bool(requested_sequence.get("usable_for_broll", True))
                if requested_sequence is not None
                else False
            )

            if requested_sequence is not None and requested_duration >= 0.5 and seq_usable:
                selected_sequence = requested_sequence
                route = "verified_direct"
                source_verified = True
                fallback_applied = False
                fallback_type: str | None = None
                match_details: JsonDict = {
                    "directive_priority": _as_str(directive.get("priority"), default="preferred")
                    or "preferred",
                    "selection_scope": "requested_sequence",
                }
            else:
                source_qc_rejected = (
                    requested_sequence is not None and requested_duration >= 0.5 and not seq_usable
                )
                selected_sequence, match_details = _find_fallback_sequence(
                    requested_sequence_id=requested_sequence_id,
                    requested_sequence=requested_sequence,
                    segment=segment,
                    segment_window=segment_window,
                    segment_mid=segment_mid,
                    sequences=sequences,
                    used_sequence_ids=used_sequence_ids,
                )
                if source_qc_rejected:
                    match_details["source_qc_rejected"] = True
                    match_details["source_qc_block_reasons"] = (
                        requested_sequence.get("block_reasons", [])
                        if requested_sequence is not None
                        else []
                    )
                route = "fallback_substitution"
                source_verified = False
                fallback_applied = True
                fallback_type = "timeline_uniform"

            if selected_sequence is None:
                continue

            selected_sequence_id = _as_str(selected_sequence.get("id"), default="")
            seq_start, seq_end = _sequence_bounds(selected_sequence)
            if seq_end <= seq_start:
                continue

            target_duration = target_durations[directive_index]
            bounded_duration = min(max(0.0, target_duration), seq_end - seq_start)
            in_point = seq_start
            out_point = seq_start + bounded_duration
            if out_point > seq_end:
                out_point = seq_end
                in_point = max(seq_start, out_point - bounded_duration)
            if out_point <= in_point:
                continue

            shot = ShotCandidate(
                shot_id=f"shot_{shot_counter:04d}",
                sequence_id=selected_sequence_id,
                in_point=in_point,
                out_point=out_point,
                confidence=0.95 if source_verified else 0.6,
                route=route,
                match_details=match_details,
                fallback_type=fallback_type,
                original_sequence_id=requested_sequence_id or selected_sequence_id,
                target_duration_sec=target_duration,
                source_verified=source_verified,
                fallback_applied=fallback_applied,
            )
            shot_counter += 1
            segment_shots.append(shot.to_dict())
            used_shots[shot.shot_id] = 1
            used_sequence_ids.add(selected_sequence_id)

        segment_shots, shot_counter = _bridge_directive_gaps(
            segment_shots=segment_shots,
            segment=segment,
            sequences=sequences,
            used_sequence_ids=used_sequence_ids,
            shot_counter=shot_counter,
            logger=logger,
        )

        assignments.append(
            {
                "segment_id": segment_id,
                "segment_index": _as_int(segment.get("index"), default=index),
                "coverage": len(segment_shots) > 0,
                "shots": segment_shots,
            }
        )

    return assignments


_SEMANTIC_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "will",
        "would",
        "could",
        "should",
        "may",
        "might",
        "shall",
        "can",
        "in",
        "on",
        "at",
        "to",
        "for",
        "of",
        "with",
        "by",
        "from",
        "up",
        "about",
        "into",
        "through",
        "during",
        "before",
        "after",
        "and",
        "but",
        "or",
        "nor",
        "not",
        "no",
        "so",
        "yet",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "he",
        "she",
        "they",
        "them",
        "his",
        "her",
        "their",
        "we",
        "you",
        "i",
        "me",
        "what",
        "which",
        "who",
        "whom",
        "how",
        "when",
        "where",
        "why",
        "if",
        "then",
        "than",
        "more",
        "most",
        "very",
        "just",
        "also",
    }
)


def _compute_semantic_score(
    segment_text: str,
    sequence: JsonDict,
    *,
    stopwords: frozenset[str] | None = None,
) -> tuple[float, list[str]]:
    if not segment_text or not sequence:
        return 0.0, []

    stops = stopwords or _SEMANTIC_STOPWORDS

    narration_words: set[str] = set()
    for word in segment_text.lower().split():
        cleaned = word.strip(".,!?;:'\"()-")
        if len(cleaned) > 2 and cleaned not in stops:
            narration_words.add(cleaned)

    if not narration_words:
        return 0.0, []

    seq_texts: list[str] = []
    summary = sequence.get("summary")
    if isinstance(summary, str):
        seq_texts.append(summary.lower())
    chars = sequence.get("characters")
    if isinstance(chars, list):
        seq_texts.extend(c.lower() for c in chars if isinstance(c, str))
    emotions = sequence.get("emotion_tags")
    if isinstance(emotions, list):
        seq_texts.extend(e.lower() for e in emotions if isinstance(e, str))
    func = sequence.get("narrative_function")
    if isinstance(func, str):
        seq_texts.append(func.lower())
    dialogue = sequence.get("dialogue_summary")
    if isinstance(dialogue, str):
        seq_texts.append(dialogue.lower())

    seq_text_combined = " ".join(seq_texts)
    if not seq_text_combined:
        return 0.0, []

    matched: list[str] = [word for word in narration_words if word in seq_text_combined]
    if not matched:
        return 0.0, []

    score = min(1.0, len(matched) / max(1, len(narration_words)))
    return round(score, 3), matched


def _bridge_directive_gaps(
    *,
    segment_shots: list[JsonDict],
    segment: JsonDict,
    sequences: list[JsonDict],
    used_sequence_ids: set[str],
    shot_counter: int,
    logger: logging.Logger,
) -> tuple[list[JsonDict], int]:
    """Fill large source-timeline gaps between directive shots with bridge sequences."""
    if len(segment_shots) < 2:
        return segment_shots, shot_counter

    segment_window = _segment_time_range(segment=segment, sequences=sequences)
    if segment_window is None:
        return segment_shots, shot_counter

    max_gap = _segment_gap_budget(segment, sequences, logger) * 0.8

    selected = [
        ShotCandidate(
            shot_id=_as_str(s.get("shot_id"), default=""),
            sequence_id=_as_str(s.get("sequence_id"), default=""),
            in_point=_as_float(s.get("in_point"), default=0.0),
            out_point=_as_float(s.get("out_point"), default=0.0),
            confidence=_as_float(s.get("confidence"), default=0.5),
            route=_as_str(s.get("route"), default=""),
            match_details=_as_dict(s.get("match_details")),
            fallback_type=_as_str(s.get("fallback_type"), default="") or None,
            original_sequence_id=_as_str(s.get("original_sequence_id"), default=""),
            target_duration_sec=_as_float(s.get("target_duration_sec"), default=0.0),
            source_verified=bool(s.get("source_verified", False)),
            fallback_applied=bool(s.get("fallback_applied", False)),
        )
        for s in segment_shots
    ]
    selected.sort(key=lambda c: (c.in_point, c.out_point, c.shot_id))

    segment_text = _as_str(segment.get("text"), default="")
    candidates: list[ShotCandidate] = []
    existing_seq_ids = {c.sequence_id for c in selected}
    for seq in sequences:
        seq_id = _as_str(seq.get("id"), default="")
        if not seq_id or seq_id in existing_seq_ids or seq_id in used_sequence_ids:
            continue
        if not bool(seq.get("usable_for_broll", True)):
            continue
        if _sequence_duration(seq) < 0.5:
            continue
        seq_start, seq_end = _sequence_bounds(seq)
        if seq_end <= segment_window[0] or seq_start >= segment_window[1]:
            continue
        sem_score, matched_keywords = _compute_semantic_score(segment_text, seq)
        if sem_score > 0:
            confidence = min(0.75, 0.4 + sem_score * 0.35)
            match_details: JsonDict = {
                "reason": "semantic_gap_fill",
                "matched_keywords": matched_keywords,
                "semantic_score": sem_score,
            }
        else:
            confidence = 0.4
            match_details = {"reason": "source_continuity_fill"}
        candidates.append(
            ShotCandidate(
                shot_id=f"bridge_{seq_id}",
                sequence_id=seq_id,
                in_point=seq_start,
                out_point=seq_end,
                confidence=confidence,
                route="gap_bridge",
                match_details=match_details,
                fallback_type=None,
                original_sequence_id=seq_id,
                target_duration_sec=max(0.0, seq_end - seq_start),
                source_verified=False,
                fallback_applied=True,
            )
        )

    if not candidates:
        return segment_shots, shot_counter

    original_ids = {c.shot_id for c in selected}
    expanded = _expand_selection_for_gap_coverage(
        selected=selected,
        candidates=candidates,
        source_window=segment_window,
        max_gap_sec=max_gap,
    )

    result = list(segment_shots)
    bridge_count = 0
    for shot in expanded:
        if shot.shot_id in original_ids:
            continue
        shot_id = f"shot_{shot_counter:04d}"
        shot_counter += 1
        bridge_count += 1
        used_sequence_ids.add(shot.sequence_id)
        result.append(
            ShotCandidate(
                shot_id=shot_id,
                sequence_id=shot.sequence_id,
                in_point=shot.in_point,
                out_point=shot.out_point,
                confidence=shot.confidence,
                route="gap_bridge",
                match_details=shot.match_details,
                fallback_type=None,
                original_sequence_id=shot.sequence_id,
                target_duration_sec=shot.target_duration_sec,
                source_verified=False,
                fallback_applied=True,
            ).to_dict()
        )

    # Sort all shots (directive + bridge) by source in_point so downstream
    # layout engines encounter them in chronological order.  Without this,
    # bridge shots appended after directives cause backward source jumps
    # that enforce_monotonic_source would incorrectly "fix". — Jimi
    result.sort(
        key=lambda s: _as_float(
            s.get("in_point") if isinstance(s, dict) else getattr(s, "in_point", 0),
            default=0.0,
        )
    )

    if bridge_count > 0:
        segment_id = _as_str(segment.get("id"), default="?")
        logger.info(
            "Gap bridge: %s added %d bridge shots (max_gap=%.0fs)",
            segment_id,
            bridge_count,
            max_gap,
        )

    return result, shot_counter


def _voiceover_duration_by_segment(voiceover_timestamps: list[JsonDict]) -> dict[str, float]:
    result: dict[str, float] = {}
    for item in voiceover_timestamps:
        segment_id = _as_str(item.get("segment_id"), default="")
        if not segment_id:
            continue
        duration_sec = _as_float(item.get("duration_sec"), default=0.0)
        if duration_sec <= 0.0:
            start_sec = _as_float(item.get("start_sec"), default=0.0)
            end_sec = _as_float(item.get("end_sec"), default=0.0)
            duration_sec = max(0.0, end_sec - start_sec)
        result[segment_id] = max(0.0, duration_sec)
    return result


def _split_target_duration_by_priority(
    *, total_duration_sec: float, planned_shots: list[JsonDict]
) -> list[float]:
    if not planned_shots:
        return []
    weights: list[float] = []
    for directive in planned_shots:
        priority = _as_str(directive.get("priority"), default="preferred")
        if priority == "must_use":
            weights.append(1.2)
        elif priority == "optional":
            weights.append(0.8)
        else:
            weights.append(1.0)
    total_weight = sum(weights)
    if total_weight <= 0.0:
        return [0.0 for _ in planned_shots]
    return [total_duration_sec * (weight / total_weight) for weight in weights]


def _find_fallback_sequence(
    *,
    requested_sequence_id: str,
    requested_sequence: JsonDict | None,
    segment: JsonDict,
    segment_window: tuple[float, float] | None,
    segment_mid: float,
    sequences: list[JsonDict],
    used_sequence_ids: set[str],
) -> tuple[JsonDict | None, JsonDict]:
    if requested_sequence is not None:
        ref_mid = _range_midpoint(_sequence_bounds(requested_sequence))
    else:
        ref_mid = segment_mid

    window_candidates: list[JsonDict] = []
    if segment_window is not None and segment_window[1] > segment_window[0]:
        span = segment_window[1] - segment_window[0]
        padding = span * 0.1
        search_window = (segment_window[0] - padding, segment_window[1] + padding)
        window_candidates = _sorted_fallback_candidates(
            sequences=sequences,
            search_window=search_window,
            chapter_id="",
            reference_mid=ref_mid,
            used_sequence_ids=used_sequence_ids,
        )
        if window_candidates:
            selected = window_candidates[0]
            return selected, {
                "fallback_scope": "same_time_window",
                "requested_sequence_id": requested_sequence_id,
            }

    chapter_id = _as_str(segment.get("chapter_id"), default="")
    chapter_candidates = _sorted_fallback_candidates(
        sequences=sequences,
        search_window=None,
        chapter_id=chapter_id,
        reference_mid=ref_mid,
        used_sequence_ids=used_sequence_ids,
    )
    if chapter_candidates:
        selected = chapter_candidates[0]
        return selected, {
            "fallback_scope": "same_chapter",
            "requested_sequence_id": requested_sequence_id,
        }

    global_candidates = _sorted_fallback_candidates(
        sequences=sequences,
        search_window=None,
        chapter_id="",
        reference_mid=ref_mid,
        used_sequence_ids=used_sequence_ids,
    )
    if global_candidates:
        selected = global_candidates[0]
        return selected, {
            "fallback_scope": "global_nearest",
            "requested_sequence_id": requested_sequence_id,
        }

    return None, {
        "fallback_scope": "none",
        "requested_sequence_id": requested_sequence_id,
    }


def _sorted_fallback_candidates(
    *,
    sequences: list[JsonDict],
    search_window: tuple[float, float] | None,
    chapter_id: str,
    reference_mid: float,
    used_sequence_ids: set[str],
) -> list[JsonDict]:
    selected: list[JsonDict] = []
    for seq in sequences:
        seq_id = _as_str(seq.get("id"), default="")
        if not seq_id or seq_id in used_sequence_ids:
            continue
        if _sequence_duration(seq) < 0.5:
            continue
        if not bool(seq.get("usable_for_broll", True)):
            continue
        if chapter_id and _as_str(seq.get("chapter_id"), default="") != chapter_id:
            continue
        if search_window is not None:
            seq_bounds = _sequence_bounds(seq)
            if _range_overlap(seq_bounds, search_window) <= 0.0:
                continue
        selected.append(seq)

    selected.sort(
        key=lambda seq: (
            abs(_range_midpoint(_sequence_bounds(seq)) - reference_mid),
            _as_float(seq.get("start_sec"), default=0.0),
            _as_str(seq.get("id"), default=""),
        )
    )
    return selected


def _sequence_bounds(sequence: JsonDict) -> tuple[float, float]:
    start = _as_float(sequence.get("start_sec"), default=0.0)
    end = _as_float(sequence.get("end_sec"), default=0.0)
    if end < start:
        return (start, start)
    return (start, end)


def _sequence_duration(sequence: JsonDict | None) -> float:
    if sequence is None:
        return 0.0
    explicit = _as_float(sequence.get("duration_sec"), default=0.0)
    if explicit > 0.0:
        return explicit
    start, end = _sequence_bounds(sequence)
    return max(0.0, end - start)


def _plan_segment_by_timeline(
    *,
    segment: JsonDict,
    seq_map: dict[str, JsonDict],
    target_cuts_per_min: float,
    used_shots: dict[str, int],
    logger: logging.Logger,
) -> list[ShotCandidate]:
    """Select shots by chronological distribution from sequence_id_range.

    1. Resolve sequences from the segment's assigned range.
    2. Determine target clip count from break_points or cuts-per-minute.
    3. Select sequences via distributed sampling with narrative weighting.
    4. Mark head/tail shots as bridge candidates for module 11.
    5. Return in strict chronological order. — Jimi
    """
    segment_id = _as_str(segment.get("id"), default="")
    seq_id_range = _as_str_list(segment.get("sequence_id_range"))
    break_points = segment.get("break_points")

    # Resolve sequences in source order
    seg_sequences: list[JsonDict] = []
    for sid in seq_id_range:
        seq = seq_map.get(sid)
        if seq is not None:
            seg_sequences.append(seq)

    if not seg_sequences:
        logger.warning("segment %s: sequence_id_range resolved to 0 sequences", segment_id)
        return []

    # Target clip count: prefer break_points count, fall back to cuts-per-minute
    if isinstance(break_points, list) and len(break_points) > 0:
        target_clips = len(break_points) + 1
    else:
        seg_duration = _estimate_segment_duration(segment)
        target_clips = max(2, round(seg_duration / 60.0 * max(4.0, target_cuts_per_min)))

    # Select sequences with distributed sampling + narrative weighting
    if target_clips >= len(seg_sequences):
        selected_seqs = list(seg_sequences)
    else:
        selected_seqs = _weighted_distributed_sample(seg_sequences, target_clips)

    # Convert selected sequences to ShotCandidates
    candidates: list[ShotCandidate] = []
    for seq in selected_seqs:
        seq_id = _as_str(seq.get("id"), default="")
        narrative_func = _as_str(seq.get("narrative_function"), default="")
        shots = _as_list_of_dicts(seq.get("shots"))

        if not shots:
            # Sequence without explicit shots: use sequence bounds
            in_pt = _as_float(seq.get("start_sec"), default=0.0)
            out_pt = _as_float(seq.get("end_sec"), default=0.0)
            if out_pt > in_pt:
                candidates.append(
                    ShotCandidate(
                        shot_id=f"vshot_{seq_id}",
                        sequence_id=seq_id,
                        in_point=in_pt,
                        out_point=out_pt,
                        confidence=0.5,
                        route="timeline_distributed",
                        match_details={"narrative_function": narrative_func},
                        fallback_type=None,
                        original_sequence_id=seq_id,
                        target_duration_sec=max(0.0, out_pt - in_pt),
                        source_verified=False,
                        fallback_applied=False,
                    )
                )
            continue

        for shot in shots:
            shot_id = _as_str(shot.get("id"), default="")
            if not shot_id:
                continue
            in_pt = _as_float(shot.get("start_sec"), default=0.0)
            out_pt = _as_float(shot.get("end_sec"), default=0.0)
            if out_pt <= in_pt:
                continue
            if used_shots.get(shot_id, 0) > 0:
                continue
            candidates.append(
                ShotCandidate(
                    shot_id=shot_id,
                    sequence_id=seq_id,
                    in_point=in_pt,
                    out_point=out_pt,
                    confidence=0.5,
                    route="timeline_distributed",
                    match_details={"narrative_function": narrative_func},
                    fallback_type=None,
                    original_sequence_id=seq_id,
                    target_duration_sec=max(0.0, out_pt - in_pt),
                    source_verified=False,
                    fallback_applied=False,
                )
            )

    # Ensure strict chronological order
    candidates.sort(key=lambda c: (c.in_point, c.out_point, c.shot_id))

    # Mark head/tail as bridge candidates for module 11 continuity
    if len(candidates) >= 2:
        candidates[0] = _tag_bridge_candidate(candidates[0], boundary="head")
        candidates[-1] = _tag_bridge_candidate(candidates[-1], boundary="tail")
    elif len(candidates) == 1:
        candidates[0] = _tag_bridge_candidate(candidates[0], boundary="head")

    logger.info(
        "segment %s: timeline distributed %d shots from %d sequences (target=%d)",
        segment_id,
        len(candidates),
        len(seg_sequences),
        target_clips,
    )
    return candidates


def _weighted_distributed_sample(
    sequences: list[JsonDict],
    target_count: int,
) -> list[JsonDict]:
    """Select target_count sequences with even distribution + narrative weighting.

    Uses distributed index sampling as the base, then swaps in higher-weight
    neighbors when possible. Preserves chronological order. — Jimi
    """
    if target_count >= len(sequences):
        return list(sequences)
    if target_count <= 0:
        return []

    # Base: evenly distributed indices
    indices = _distributed_indices(total=len(sequences), count=target_count)
    selected_set = set(indices)

    # Light adjustment: swap low-weight selections for higher-weight neighbors.
    # Only swap within ±1 position to avoid disrupting distribution. — Jimi
    for i in range(len(sequences)):
        if i in selected_set:
            continue
        func = _as_str(sequences[i].get("narrative_function"), default="")
        weight = _NARRATIVE_WEIGHTS.get(func, 1.0)
        if weight <= 1.0:
            continue
        # Check if an adjacent selected sequence has lower weight
        for neighbor in (i - 1, i + 1):
            if neighbor not in selected_set or not (0 <= neighbor < len(sequences)):
                continue
            nb_func = _as_str(sequences[neighbor].get("narrative_function"), default="")
            nb_weight = _NARRATIVE_WEIGHTS.get(nb_func, 1.0)
            if nb_weight < weight:
                selected_set.discard(neighbor)
                selected_set.add(i)
                break

    return [sequences[i] for i in sorted(selected_set)]


def _apply_reuse_penalty(
    candidates: list[ShotCandidate],
    used_shots: dict[str, int],
    max_reuse_penalty: float,
) -> list[ShotCandidate]:
    adjusted: list[ShotCandidate] = []
    for candidate in candidates:
        confidence = candidate.confidence
        if used_shots.get(candidate.shot_id, 0) > 0:
            confidence = max(0.0, confidence - max_reuse_penalty)
        adjusted.append(
            ShotCandidate(
                shot_id=candidate.shot_id,
                sequence_id=candidate.sequence_id,
                in_point=candidate.in_point,
                out_point=candidate.out_point,
                confidence=round(confidence, 3),
                route=candidate.route,
                match_details=dict(candidate.match_details),
                fallback_type=candidate.fallback_type,
                original_sequence_id=candidate.original_sequence_id,
                target_duration_sec=candidate.target_duration_sec,
                source_verified=candidate.source_verified,
                fallback_applied=candidate.fallback_applied,
            )
        )
    return adjusted


def _estimate_segment_duration(
    segment: JsonDict,
    target_wpm: float = 150.0,
) -> float:
    """Estimate narration duration from word count when TTS data unavailable. — Jimi"""
    explicit = _as_float(segment.get("duration_sec"), default=0.0)
    if explicit > 0.0:
        return explicit
    word_count = _as_int(segment.get("word_count"), default=0)
    if word_count > 0 and target_wpm > 0.0:
        return float(word_count) / target_wpm * 60.0
    return 60.0


def _select_sufficient_candidates(
    candidates: list[ShotCandidate],
    target_duration_sec: float,
    *,
    preserve_source_order: bool,
) -> list[ShotCandidate]:
    """Select enough shots so total source duration >= target * 1.1.
    Uses 1.1x buffer per Oracle review. Min 2 shots. — Jimi"""
    dedup: dict[str, ShotCandidate] = {}
    for candidate in candidates:
        existing = dedup.get(candidate.shot_id)
        if existing is None or candidate.confidence > existing.confidence:
            dedup[candidate.shot_id] = candidate
    if preserve_source_order:
        ordered = sorted(
            dedup.values(), key=lambda item: (item.in_point, item.out_point, item.shot_id)
        )
    else:
        ordered = sorted(
            dedup.values(), key=lambda item: (-item.confidence, item.in_point, item.shot_id)
        )
    if not ordered:
        return []

    target = target_duration_sec * 1.1
    if preserve_source_order:
        stratified = _select_distributed_candidates(ordered=ordered, target_source_sec=target)
        if stratified:
            return stratified

    selected: list[ShotCandidate] = []
    total_source = 0.0

    for candidate in ordered:
        selected.append(candidate)
        total_source += max(0.0, candidate.out_point - candidate.in_point)
        if total_source >= target and len(selected) >= 2:
            break

    if len(selected) < 2 and len(ordered) >= 2:
        selected = list(ordered[:2])

    return selected


def _select_distributed_candidates(
    *,
    ordered: list[ShotCandidate],
    target_source_sec: float,
) -> list[ShotCandidate]:
    if not ordered:
        return []
    if len(ordered) <= 2:
        return list(ordered)

    total_available = sum(max(0.0, item.out_point - item.in_point) for item in ordered)
    if total_available <= 0.0:
        return list(ordered[:2])

    avg_duration = total_available / float(len(ordered))
    estimated_count = max(2, int(round(target_source_sec / max(0.001, avg_duration))))
    desired_count = min(len(ordered), estimated_count)

    selected_indices = _distributed_indices(total=len(ordered), count=desired_count)
    selected = [ordered[index] for index in selected_indices]
    selected_set = set(selected_indices)
    total_source = sum(max(0.0, item.out_point - item.in_point) for item in selected)

    if total_source >= target_source_sec or len(selected) == len(ordered):
        return selected

    for index, candidate in enumerate(ordered):
        if index in selected_set:
            continue
        selected.append(candidate)
        selected_set.add(index)
        total_source += max(0.0, candidate.out_point - candidate.in_point)
        if total_source >= target_source_sec:
            break

    selected.sort(key=lambda item: (item.in_point, item.out_point, item.shot_id))
    return selected


def _distributed_indices(*, total: int, count: int) -> list[int]:
    if total <= 0 or count <= 0:
        return []
    if count >= total:
        return list(range(total))

    last_index = total - 1
    indices = {int(round((position * last_index) / float(count - 1))) for position in range(count)}

    next_index = 0
    while len(indices) < count:
        if next_index not in indices:
            indices.add(next_index)
        next_index += 1
        if next_index >= total:
            break

    ordered_indices = sorted(indices)
    return ordered_indices[:count]


def _expand_selection_for_gap_coverage(
    *,
    selected: list[ShotCandidate],
    candidates: list[ShotCandidate],
    source_window: tuple[float, float],
    max_gap_sec: float,
) -> list[ShotCandidate]:
    dedup_candidates: dict[str, ShotCandidate] = {}
    for candidate in candidates:
        existing = dedup_candidates.get(candidate.shot_id)
        if existing is None or candidate.confidence > existing.confidence:
            dedup_candidates[candidate.shot_id] = candidate

    selected_map: dict[str, ShotCandidate] = {
        candidate.shot_id: candidate for candidate in selected
    }
    ordered_candidates = sorted(
        dedup_candidates.values(), key=lambda item: (item.in_point, item.out_point, item.shot_id)
    )

    exhausted_gaps: set[tuple[float, float]] = set()

    while True:
        ordered_selected = sorted(
            selected_map.values(), key=lambda item: (item.in_point, item.out_point, item.shot_id)
        )
        gaps = _compute_source_gaps(ordered_selected, source_window)
        if not gaps:
            return ordered_selected

        actionable = [g for g in gaps if g[1] - g[0] > max_gap_sec and g not in exhausted_gaps]
        if not actionable:
            return ordered_selected

        target_gap = max(actionable, key=lambda item: item[1] - item[0])
        gap_mid = (target_gap[0] + target_gap[1]) / 2.0
        best: ShotCandidate | None = None
        best_score: tuple[float, float, float, float] | None = None
        for candidate in ordered_candidates:
            if candidate.shot_id in selected_map:
                continue
            overlap = _range_overlap((candidate.in_point, candidate.out_point), target_gap)
            if overlap <= 0.0 and not (target_gap[0] <= candidate.in_point <= target_gap[1]):
                continue
            center = (candidate.in_point + candidate.out_point) / 2.0
            distance = abs(center - gap_mid)
            duration = max(0.0, candidate.out_point - candidate.in_point)
            score = (candidate.confidence, overlap, -distance, duration)
            if best_score is None or score > best_score:
                best = candidate
                best_score = score

        if best is None:
            exhausted_gaps.add(target_gap)
            continue
        selected_map[best.shot_id] = best


def _compute_source_gaps(
    selected: list[ShotCandidate],
    source_window: tuple[float, float],
) -> list[tuple[float, float]]:
    start, end = source_window
    if end <= start:
        return []
    if not selected:
        return [(start, end)]

    gaps: list[tuple[float, float]] = []
    first_start = max(start, selected[0].in_point)
    if first_start > start:
        gaps.append((start, first_start))
    for idx in range(1, len(selected)):
        prev = selected[idx - 1]
        curr = selected[idx]
        gap_start = min(end, max(start, prev.out_point))
        gap_end = min(end, max(start, curr.in_point))
        if gap_end > gap_start:
            gaps.append((gap_start, gap_end))
    last_end = min(end, max(start, selected[-1].out_point))
    if end > last_end:
        gaps.append((last_end, end))
    return gaps


def _hard_fallback_first_shot(sequences: list[JsonDict]) -> ShotCandidate | None:
    for sequence in sequences:
        sequence_id = str(sequence.get("id", ""))
        shots = _as_list_of_dicts(sequence.get("shots"))
        for shot in shots:
            shot_id = str(shot.get("id", "")).strip()
            if not shot_id:
                continue
            in_point = _as_float(shot.get("start_sec"), default=0.0)
            out_point = _as_float(shot.get("end_sec"), default=0.0)
            if out_point <= in_point:
                continue
            return ShotCandidate(
                shot_id=shot_id,
                sequence_id=sequence_id,
                in_point=in_point,
                out_point=out_point,
                confidence=0.1,
                route="fallback_timeline",
                match_details={"reason": "hard_fallback_first_shot"},
                fallback_type="timeline_uniform",
                original_sequence_id=sequence_id,
                target_duration_sec=max(0.0, out_point - in_point),
                source_verified=False,
                fallback_applied=True,
            )
    return None


def _compute_total_duration(sequences: list[JsonDict]) -> float:
    """Return the end boundary of usable content.

    Sequences flagged ``usable_for_broll=False`` (credits, endcards, title
    overlays) are excluded so that gap calculations reflect the real content
    boundary rather than the raw file duration.  When no sequence carries the
    field (legacy data), all sequences are counted — backward compatible.
    """
    max_end = 0.0
    for sequence in sequences:
        if sequence.get("usable_for_broll", True) is False:
            continue
        end_sec = _as_float(sequence.get("end_sec"), default=0.0)
        if end_sec > max_end:
            max_end = end_sec
    return max_end


def _route_by_beat_marker(
    *,
    segment_index: int,
    total_segments: int,
    beat_markers: list[JsonDict],
    segment: JsonDict,
    sequences: list[JsonDict],
    total_duration_sec: float,
    target_duration_sec: float,
    target_cuts_per_min: float,
    source_window: tuple[float, float] | None,
) -> list[ShotCandidate]:
    segment_markers = _as_list_of_dicts(segment.get("beat_markers"))
    active_markers = segment_markers or beat_markers
    if not active_markers or total_duration_sec <= 0.0:
        return []

    if source_window is not None and source_window[1] > source_window[0]:
        segment_start, segment_end = source_window
        prefer_source_order = True
    else:
        segment_start = (float(segment_index) / float(total_segments)) * total_duration_sec
        segment_end = (float(segment_index + 1) / float(total_segments)) * total_duration_sec
        prefer_source_order = False
    segment_mid = (segment_start + segment_end) / 2.0

    matched_markers = [
        marker
        for marker in active_markers
        if _range_overlap(_time_range(marker), (segment_start, segment_end)) > 0.0
    ]
    if not matched_markers:
        nearest = min(
            active_markers,
            key=lambda marker: abs(_range_midpoint(_time_range(marker)) - segment_mid),
        )
        matched_markers = [nearest]

    selected_shots: list[ShotCandidate] = []
    candidate_pool: list[ShotCandidate] = []
    seen_ids: set[str] = set()
    preferred_count = max(
        2,
        int(round(max(1.0, target_duration_sec) / 60.0 * max(4.0, target_cuts_per_min))),
    )
    target_source = max(4.0, target_duration_sec * 1.1)
    total_source = 0.0

    for marker in matched_markers:
        time_start, time_end = _time_range(marker)
        beat_type = _as_str(marker.get("beat_type"), default="beat")
        marker_shots = _shots_in_range(
            sequences,
            time_start,
            time_end,
            center=segment_mid,
            prefer_source_order=prefer_source_order,
            route="beat_anchor",
        )
        candidate_pool.extend(marker_shots)
        for shot in marker_shots:
            if shot.shot_id in seen_ids:
                continue
            seen_ids.add(shot.shot_id)
            selected_shots.append(
                ShotCandidate(
                    shot_id=shot.shot_id,
                    sequence_id=shot.sequence_id,
                    in_point=shot.in_point,
                    out_point=shot.out_point,
                    confidence=0.35,
                    route="beat_anchor",
                    match_details={
                        "beat_type": beat_type,
                        "window_start_sec": round(time_start, 3),
                        "window_end_sec": round(time_end, 3),
                    },
                    fallback_type=None,
                    original_sequence_id=shot.sequence_id,
                    target_duration_sec=max(0.0, shot.out_point - shot.in_point),
                    source_verified=False,
                    fallback_applied=False,
                )
            )
            total_source += max(0.0, shot.out_point - shot.in_point)
            if len(selected_shots) >= preferred_count and total_source >= target_source:
                return _expand_selection_for_gap_coverage(
                    selected=selected_shots,
                    candidates=candidate_pool,
                    source_window=(time_start, time_end),
                    max_gap_sec=_beat_gap_budget(
                        matched_markers=matched_markers,
                        source_window=(segment_start, segment_end),
                    ),
                )
    if selected_shots and candidate_pool:
        return _expand_selection_for_gap_coverage(
            selected=selected_shots,
            candidates=candidate_pool,
            source_window=(segment_start, segment_end),
            max_gap_sec=_beat_gap_budget(
                matched_markers=matched_markers,
                source_window=(segment_start, segment_end),
            ),
        )
    return selected_shots


def _shots_in_range(
    sequences: list[JsonDict],
    start_sec: float,
    end_sec: float,
    *,
    center: float,
    prefer_source_order: bool,
    route: str,
) -> list[ShotCandidate]:
    shots: list[ShotCandidate] = []
    for sequence in sequences:
        sequence_id = _as_str(sequence.get("id"), default="")
        for shot in _as_list_of_dicts(sequence.get("shots")):
            shot_id = _as_str(shot.get("id"), default="")
            if not shot_id:
                continue
            in_point = _as_float(shot.get("start_sec"), default=0.0)
            out_point = _as_float(shot.get("end_sec"), default=0.0)
            if out_point <= in_point:
                continue
            if _range_overlap((in_point, out_point), (start_sec, end_sec)) <= 0.0:
                continue
            shots.append(
                ShotCandidate(
                    shot_id=shot_id,
                    sequence_id=sequence_id,
                    in_point=in_point,
                    out_point=out_point,
                    confidence=0.35,
                    route=route,
                    match_details={},
                    fallback_type=None,
                    original_sequence_id=sequence_id,
                    target_duration_sec=max(0.0, out_point - in_point),
                    source_verified=False,
                    fallback_applied=False,
                )
            )
    if prefer_source_order:
        shots.sort(key=lambda item: (item.in_point, item.out_point, item.shot_id))
    else:
        shots.sort(
            key=lambda item: (
                abs(((item.in_point + item.out_point) / 2.0) - center),
                -max(0.0, item.out_point - item.in_point),
                item.shot_id,
            )
        )
    return shots


def _time_range(marker: JsonDict) -> tuple[float, float]:
    time_range = _as_dict(marker.get("time_range"))
    start = _as_float(time_range.get("start"), default=0.0)
    end = _as_float(time_range.get("end"), default=0.0)
    if end < start:
        return (start, start)
    return (start, end)


def _filter_sequences_for_segment(
    *, segment: JsonDict, sequences: list[JsonDict]
) -> list[JsonDict]:
    sequence_ids = set(_as_str_list(segment.get("sequence_id_range")))
    if sequence_ids:
        filtered = [seq for seq in sequences if _as_str(seq.get("id"), default="") in sequence_ids]
        if filtered:
            return filtered

    source_window = _segment_time_range(segment=segment, sequences=sequences)
    if source_window is None:
        return list(sequences)
    start, end = source_window
    filtered = [
        seq
        for seq in sequences
        if _as_float(seq.get("end_sec"), default=0.0) > start
        and _as_float(seq.get("start_sec"), default=0.0) < end
    ]
    return filtered or list(sequences)


def _segment_time_range(
    *, segment: JsonDict, sequences: list[JsonDict]
) -> tuple[float, float] | None:
    raw_time_range = _as_dict(segment.get("time_range"))
    start = _as_float(raw_time_range.get("start"), default=0.0)
    end = _as_float(raw_time_range.get("end"), default=0.0)
    if end > start:
        return (start, end)

    if not sequences:
        return None
    min_start = min(_as_float(seq.get("start_sec"), default=0.0) for seq in sequences)
    max_end = max(_as_float(seq.get("end_sec"), default=0.0) for seq in sequences)
    if max_end <= min_start:
        return None
    return (min_start, max_end)


def _segment_gap_budget(
    segment: JsonDict,
    sequences: list[JsonDict],
    logger: logging.Logger | None = None,
) -> float:
    """Compute max tolerable source-gap for a segment.

    Priority: LLM-provided value → density-based fallback → section override.
    """
    # --- Priority 1: LLM-determined value from Module 08 -----------------
    llm_gap = segment.get("max_source_gap_sec")
    if isinstance(llm_gap, (int, float)) and float(llm_gap) >= 10.0:
        budget = max(10.0, min(float(llm_gap), 45.0))
    else:
        # --- Priority 2: density-based fallback ---------------------------
        seg_range = _as_str_list(segment.get("sequence_id_range"))
        if seg_range:
            mapped = [s for s in sequences if _as_str(s.get("id"), default="") in set(seg_range)]
        else:
            mapped = []
        if len(mapped) >= 2:
            durations = [
                max(
                    0.0,
                    _as_float(s.get("end_sec"), default=0.0)
                    - _as_float(s.get("start_sec"), default=0.0),
                )
                for s in mapped
            ]
            avg_dur = sum(durations) / len(durations) if durations else 30.0
            budget = max(10.0, min(avg_dur * 2.0, 45.0))
        else:
            budget = 45.0

    # --- Section override: always tighten for climax/resolution/closing ---
    section = _as_str(segment.get("section"), default="").lower()
    if section in {"climax", "resolution", "closing"}:
        budget = min(budget, 20.0)

    if logger is not None:
        logger.info(
            "gap_budget seg=%s llm=%s density_fallback=%s final=%s",
            _as_str(segment.get("id"), default="?"),
            llm_gap,
            "no" if isinstance(llm_gap, (int, float)) and float(llm_gap) >= 10.0 else "yes",
            round(budget, 1),
        )

    return budget


def _beat_gap_budget(
    *,
    matched_markers: list[JsonDict],
    source_window: tuple[float, float],
) -> float:
    beat_types = {
        _as_str(marker.get("beat_type"), default="").lower() for marker in matched_markers
    }
    window_span = max(0.0, source_window[1] - source_window[0])
    if beat_types & {"reveal", "climax", "close", "payoff"}:
        return 45.0
    if beat_types & {"hook", "escalation"}:
        return 60.0
    if window_span >= 180.0:
        return 60.0
    return 90.0


def _split_text_into_sentences(text: str) -> list[str]:
    import re as _re

    parts = _re.split(r"(?<=[.!?])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def _reorder_shots_by_sentence_alignment(
    shots: list[ShotCandidate],
    segment_text: str,
    scoped_sequences: list[JsonDict],
    source_window: tuple[float, float] | None,
) -> list[ShotCandidate] | None:
    """Reorder *shots* so their sequence matches narration sentence progression.

    Assigns each shot a narrative-position score combining keyword overlap
    with the sentence's content and a linear positional prior, then sorts
    by that position.  Returns ``None`` when reordering is inapplicable
    (e.g. < 2 sentences) so the caller can fall back to source order. — Jimi
    """
    sentences = _split_text_into_sentences(segment_text)
    if len(sentences) < 2 or len(shots) < 2:
        return None

    seq_text_map: dict[str, str] = {}
    for seq in scoped_sequences:
        seq_id = _as_str(seq.get("id"), default="")
        if not seq_id:
            continue
        parts: list[str] = []
        summary = str(seq.get("summary", "")).strip()
        if summary:
            parts.append(summary.lower())
        dialogue = str(seq.get("dialogue_summary", "")).strip()
        if dialogue:
            parts.append(dialogue.lower())
        seq_text_map[seq_id] = " ".join(parts)

    src_start = source_window[0] if source_window else 0.0
    src_end = source_window[1] if source_window else 0.0
    src_span = max(1.0, src_end - src_start)

    sentence_keywords = [extract_keywords(s) for s in sentences]
    n_sent = len(sentences)

    scored: list[tuple[float, float, ShotCandidate]] = []
    for shot in shots:
        best_score = -1.0
        best_idx = 0
        seq_text = seq_text_map.get(shot.sequence_id, "")
        shot_mid = (shot.in_point + shot.out_point) / 2.0

        for si, kws in enumerate(sentence_keywords):
            semantic = 0.0
            if kws and seq_text:
                hits = sum(1 for kw in kws if kw in seq_text)
                semantic = hits / len(kws)

            sent_ratio = si / max(1, n_sent - 1)
            expected_src = src_start + sent_ratio * src_span
            position = max(0.0, 1.0 - abs(shot_mid - expected_src) / src_span)

            combined = 0.5 * semantic + 0.5 * position
            if combined > best_score:
                best_score = combined
                best_idx = si

        scored.append((float(best_idx), shot.in_point, shot))

    scored.sort(key=lambda x: (x[0], x[1]))
    ordered = [item[2] for item in scored]
    return _stabilize_sentence_aligned_order(ordered, source_window=source_window)


def _stabilize_sentence_aligned_order(
    ordered: list[ShotCandidate],
    *,
    source_window: tuple[float, float] | None,
) -> list[ShotCandidate]:
    if len(ordered) < 3 or source_window is None:
        return ordered

    source_sorted = sorted(ordered, key=lambda item: (item.in_point, item.out_point, item.shot_id))
    first_source = source_sorted[0]
    last_source = source_sorted[-1]

    stabilized = list(ordered)
    lead_gap_sec = max(0.0, stabilized[0].in_point - first_source.in_point)
    if lead_gap_sec > 15.0:
        stabilized = [shot for shot in stabilized if shot.shot_id != first_source.shot_id]
        stabilized.insert(0, first_source)

    tail_gap_sec = max(0.0, last_source.in_point - stabilized[-1].in_point)
    if tail_gap_sec > 15.0:
        stabilized = [shot for shot in stabilized if shot.shot_id != last_source.shot_id]
        stabilized.append(last_source)

    return stabilized


def _inject_boundary_bridge_candidates(
    *,
    selected: list[ShotCandidate],
    candidates: list[ShotCandidate],
    source_window: tuple[float, float],
) -> list[ShotCandidate]:
    if not selected or not candidates:
        return selected

    source_start, source_end = source_window
    ordered_selected = sorted(
        selected, key=lambda item: (item.in_point, item.out_point, item.shot_id)
    )
    selected_ids = {item.shot_id for item in ordered_selected}

    head_gap = max(0.0, ordered_selected[0].in_point - source_start)
    tail_gap = max(0.0, source_end - ordered_selected[-1].out_point)

    ordered_candidates = sorted(
        candidates, key=lambda item: (item.in_point, item.out_point, item.shot_id)
    )
    has_head_bridge = any(_is_bridge_boundary(item, boundary="head") for item in ordered_selected)
    has_tail_bridge = any(_is_bridge_boundary(item, boundary="tail") for item in ordered_selected)
    if not has_head_bridge and ordered_selected[0].in_point <= source_start + 20.0:
        ordered_selected[0] = _tag_bridge_candidate(ordered_selected[0], boundary="head")
        has_head_bridge = True
    if not has_tail_bridge and ordered_selected[-1].out_point >= source_end - 20.0:
        ordered_selected[-1] = _tag_bridge_candidate(ordered_selected[-1], boundary="tail")
        has_tail_bridge = True

    if head_gap > 20.0 or not has_head_bridge:
        for candidate in ordered_candidates:
            if candidate.shot_id in selected_ids:
                continue
            if candidate.in_point <= source_start + 20.0:
                ordered_selected.insert(0, _tag_bridge_candidate(candidate, boundary="head"))
                selected_ids.add(candidate.shot_id)
                break

    if tail_gap > 20.0 or not has_tail_bridge:
        for candidate in reversed(ordered_candidates):
            if candidate.shot_id in selected_ids:
                continue
            if candidate.out_point >= source_end - 20.0:
                ordered_selected.append(_tag_bridge_candidate(candidate, boundary="tail"))
                selected_ids.add(candidate.shot_id)
                break

    return ordered_selected


def _tag_bridge_candidate(candidate: ShotCandidate, *, boundary: str) -> ShotCandidate:
    details = dict(candidate.match_details)
    details["bridge_candidate"] = True
    details["bridge_boundary"] = boundary
    return ShotCandidate(
        shot_id=candidate.shot_id,
        sequence_id=candidate.sequence_id,
        in_point=candidate.in_point,
        out_point=candidate.out_point,
        confidence=candidate.confidence,
        route=candidate.route,
        match_details=details,
        fallback_type=candidate.fallback_type,
        original_sequence_id=candidate.original_sequence_id,
        target_duration_sec=candidate.target_duration_sec,
        source_verified=candidate.source_verified,
        fallback_applied=candidate.fallback_applied,
    )


def _ensure_minimum_beat_candidate_presence(
    *,
    selected: list[ShotCandidate],
    candidate_pool: list[ShotCandidate],
    segment: JsonDict,
) -> list[ShotCandidate]:
    beat_markers = _as_list_of_dicts(segment.get("beat_markers"))
    segment_has_explicit_beat_signal = bool(beat_markers) or bool(
        _as_str_list(segment.get("beat_marker_refs"))
    )
    if not segment_has_explicit_beat_signal:
        return selected
    if any(candidate.route == "beat_anchor" for candidate in selected):
        return selected

    beat_candidates = [
        candidate for candidate in candidate_pool if candidate.route == "beat_anchor"
    ]
    if not beat_candidates:
        return selected

    best = max(beat_candidates, key=lambda item: (item.confidence, -item.in_point))
    if any(candidate.shot_id == best.shot_id for candidate in selected):
        return selected
    return [best] + selected


def _ensure_local_beat_path_presence(
    *,
    selected: list[ShotCandidate],
    segment: JsonDict,
    beat_markers: list[JsonDict],
    source_window: tuple[float, float] | None,
) -> list[ShotCandidate]:
    segment_level_markers = _as_list_of_dicts(segment.get("beat_markers"))
    segment_has_explicit_beat_signal = bool(segment_level_markers) or bool(
        _as_str_list(segment.get("beat_marker_refs"))
    )
    marker_local_support = _segment_has_local_beat_marker_support(
        segment=segment,
        beat_markers=beat_markers,
        source_window=source_window,
    )
    if (not segment_has_explicit_beat_signal and not marker_local_support) or not selected:
        return selected
    if any(candidate.route == "beat_anchor" for candidate in selected):
        return selected

    bridge_candidates = [
        candidate
        for candidate in selected
        if str(candidate.match_details.get("bridge_boundary", "")).strip() in {"head", "tail"}
    ]
    if not bridge_candidates:
        return selected

    upgraded_ids = {candidate.shot_id for candidate in bridge_candidates[:2]}
    upgraded: list[ShotCandidate] = []
    for candidate in selected:
        if candidate.shot_id not in upgraded_ids:
            upgraded.append(candidate)
            continue
        details = dict(candidate.match_details)
        details["inherited_beat_candidate"] = True
        details["beat_signal_source"] = "boundary_bridge"
        upgraded.append(
            ShotCandidate(
                shot_id=candidate.shot_id,
                sequence_id=candidate.sequence_id,
                in_point=candidate.in_point,
                out_point=candidate.out_point,
                confidence=candidate.confidence,
                route=candidate.route,
                match_details=details,
                fallback_type=candidate.fallback_type,
                original_sequence_id=candidate.original_sequence_id,
                target_duration_sec=candidate.target_duration_sec,
                source_verified=candidate.source_verified,
                fallback_applied=candidate.fallback_applied,
            )
        )
    return upgraded


def _segment_has_local_beat_marker_support(
    *,
    segment: JsonDict,
    beat_markers: list[JsonDict],
    source_window: tuple[float, float] | None,
) -> bool:
    if source_window is None or source_window[1] <= source_window[0]:
        return False
    segment_refs = {
        ref.strip().lower() for ref in _as_str_list(segment.get("beat_marker_refs")) if ref.strip()
    }
    for marker in beat_markers:
        marker_range = _time_range(marker)
        if _range_overlap(marker_range, source_window) <= 0.0:
            continue
        beat_type = _as_str(marker.get("beat_type"), default="").strip().lower()
        marker_id = _as_str(marker.get("id"), default="").strip().lower()
        if segment_refs and (beat_type in segment_refs or marker_id in segment_refs):
            return True
        if not segment_refs:
            return True
    return False


def _is_bridge_boundary(candidate: ShotCandidate, *, boundary: str) -> bool:
    return (
        bool(candidate.match_details.get("bridge_candidate"))
        and str(candidate.match_details.get("bridge_boundary", "")) == boundary
    )


def _range_overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def _range_midpoint(value: tuple[float, float]) -> float:
    return (value[0] + value[1]) / 2.0


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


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
            result.append(item)
    return result


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default
