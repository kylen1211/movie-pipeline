from __future__ import annotations

from typing import cast

JsonDict = dict[str, object]


def validate_plan(
    plan: JsonDict,
    coverage_threshold: float,
    total_duration_sec: float = 0.0,
) -> tuple[JsonDict, bool]:
    assignments = _as_list_of_dicts(plan.get("assignments"))
    total_segments = len(assignments)

    covered_segments = 0
    total_shots_assigned = 0
    confidence_sum = 0.0
    route_breakdown: JsonDict = {"verified_direct": 0, "fallback_substitution": 0}
    shot_use_counter: dict[str, int] = {}
    all_in_points: list[float] = []
    all_out_points: list[float] = []
    source_windows: set[tuple[int, int]] = set()
    key_beat_candidate_segments = 0
    bridge_candidate_count = 0
    literal_candidate_segments = 0
    source_verified_count = 0
    fallback_applied_count = 0
    source_qc_rejected_count = 0

    for assignment in assignments:
        shots = _as_list_of_dicts(assignment.get("shots"))
        if shots:
            covered_segments += 1
        if _has_usable_beat_supply(shots):
            key_beat_candidate_segments += 1
        bridge_candidate_count += _count_bridge_boundary_supports(shots)
        if any(
            str(shot.get("route", "")) in {"subtitle_anchor", "verified_direct"} for shot in shots
        ):
            literal_candidate_segments += 1
        for shot in shots:
            total_shots_assigned += 1
            confidence_sum += _as_float(shot.get("confidence"))
            route = str(shot.get("route", "fallback_substitution"))
            route_breakdown[route] = _as_int(route_breakdown.get(route), default=0) + 1
            if bool(shot.get("source_verified")):
                source_verified_count += 1
            if bool(shot.get("fallback_applied")):
                fallback_applied_count += 1
            shot_match = shot.get("match_details")
            if isinstance(shot_match, dict) and bool(shot_match.get("source_qc_rejected")):
                source_qc_rejected_count += 1
            shot_id = str(shot.get("shot_id", ""))
            if shot_id:
                shot_use_counter[shot_id] = shot_use_counter.get(shot_id, 0) + 1
            in_pt = _as_float(shot.get("in_point"))
            out_pt = _as_float(shot.get("out_point"))
            if out_pt > in_pt:
                all_in_points.append(in_pt)
                all_out_points.append(out_pt)
                source_windows.add((round(in_pt), round(out_pt)))

    coverage_pct = (
        round((float(covered_segments) / float(total_segments)) * 100.0, 3)
        if total_segments > 0
        else 0.0
    )
    avg_confidence = (
        round(confidence_sum / float(total_shots_assigned), 3) if total_shots_assigned > 0 else 0.0
    )
    fallback_count = _as_int(route_breakdown.get("fallback_substitution"), default=0)
    fallback_pct = (
        round((float(fallback_count) / float(total_shots_assigned)) * 100.0, 3)
        if total_shots_assigned > 0
        else 0.0
    )
    non_bridge_count = total_shots_assigned - _as_int(route_breakdown.get("gap_bridge"), default=0)
    source_verified_pct = (
        round((float(source_verified_count) / float(non_bridge_count)) * 100.0, 3)
        if non_bridge_count > 0
        else 0.0
    )
    reuse_count = sum(1 for count in shot_use_counter.values() if count > 1)

    source_span_sec = 0.0
    source_span_pct = 0.0
    if all_in_points and all_out_points:
        source_span_sec = round(max(all_out_points) - min(all_in_points), 3)
        if total_duration_sec > 0:
            source_span_pct = round(source_span_sec / total_duration_sec * 100.0, 3)

    unique_window_count = len(source_windows)
    unique_window_ratio = (
        round(float(unique_window_count) / float(total_shots_assigned), 3)
        if total_shots_assigned > 0
        else 0.0
    )

    min_inter_shot_gap_sec = float("inf")
    per_seg_coverage_ratios: list[float] = []
    for assignment in assignments:
        shots = _as_list_of_dicts(assignment.get("shots"))
        raw_src = sum(
            max(0.0, _as_float(s.get("out_point")) - _as_float(s.get("in_point"))) for s in shots
        )
        seg_budget = _as_float(assignment.get("duration_budget_sec"))
        if seg_budget > 0:
            per_seg_coverage_ratios.append(round(raw_src / seg_budget, 3))
        sorted_shots = sorted(shots, key=lambda s: _as_float(s.get("in_point")))
        for j in range(1, len(sorted_shots)):
            prev_out = _as_float(sorted_shots[j - 1].get("out_point"))
            cur_in = _as_float(sorted_shots[j].get("in_point"))
            gap = cur_in - prev_out
            if gap < min_inter_shot_gap_sec:
                min_inter_shot_gap_sec = gap
    if min_inter_shot_gap_sec == float("inf"):
        min_inter_shot_gap_sec = 0.0
    per_segment_min_source_coverage = (
        round(min(per_seg_coverage_ratios), 3) if per_seg_coverage_ratios else 0.0
    )

    source_coverage_sec = 0.0
    source_coverage_pct = 0.0
    max_source_gap_sec = 0.0
    source_end_gap_sec = 0.0
    source_end_sec = 0.0
    if total_duration_sec > 0 and all_in_points and all_out_points:
        intervals = sorted(zip(all_in_points, all_out_points), key=lambda item: item[0])
        merged: list[list[float]] = []
        for start, end in intervals:
            if not merged or start > merged[-1][1]:
                merged.append([start, end])
            else:
                merged[-1][1] = max(merged[-1][1], end)

        source_coverage_sec = round(sum(end - start for start, end in merged), 3)
        source_coverage_pct = round(source_coverage_sec / total_duration_sec * 100.0, 3)
        source_end_sec = round(merged[-1][1], 3)
        source_end_gap_sec = round(max(0.0, total_duration_sec - merged[-1][1]), 3)
        max_source_gap_sec = source_end_gap_sec
        if merged[0][0] > max_source_gap_sec:
            max_source_gap_sec = round(merged[0][0], 3)
        for idx in range(1, len(merged)):
            gap_sec = merged[idx][0] - merged[idx - 1][1]
            if gap_sec > max_source_gap_sec:
                max_source_gap_sec = round(gap_sec, 3)

    metrics: JsonDict = {
        "total_segments": total_segments,
        "total_shots_assigned": total_shots_assigned,
        "coverage_pct": coverage_pct,
        "avg_confidence": avg_confidence,
        "key_beat_candidate_segments": key_beat_candidate_segments,
        "key_beat_candidate_coverage_pct": (
            round(float(key_beat_candidate_segments) / float(total_segments) * 100.0, 3)
            if total_segments > 0
            else 0.0
        ),
        "bridge_candidate_count": bridge_candidate_count,
        "bridge_candidate_density": (
            round(float(bridge_candidate_count) / float(total_segments), 3)
            if total_segments > 0
            else 0.0
        ),
        "literal_candidate_segments": literal_candidate_segments,
        "literal_candidate_coverage_pct": (
            round(float(literal_candidate_segments) / float(total_segments) * 100.0, 3)
            if total_segments > 0
            else 0.0
        ),
        "route_breakdown": route_breakdown,
        "fallback_pct": fallback_pct,
        "source_verified_pct": source_verified_pct,
        "fallback_applied_count": fallback_applied_count,
        "source_qc_rejected_count": source_qc_rejected_count,
        "reuse_count": reuse_count,
        "source_span_sec": source_span_sec,
        "source_span_pct": source_span_pct,
        "source_coverage_sec": source_coverage_sec,
        "source_coverage_pct": source_coverage_pct,
        "max_source_gap_sec": max_source_gap_sec,
        "source_end_gap_sec": source_end_gap_sec,
        "source_end_sec": source_end_sec,
        "unique_window_count": unique_window_count,
        "unique_window_ratio": unique_window_ratio,
        "min_inter_shot_gap_sec": round(min_inter_shot_gap_sec, 3),
        "per_segment_min_source_coverage": per_segment_min_source_coverage,
    }

    threshold_pct = coverage_threshold * 100.0 if coverage_threshold <= 1.0 else coverage_threshold
    planning_mode = str(plan.get("planning_mode", ""))
    is_directive_path = planning_mode == "directive"
    diversity_fail = total_duration_sec > 0 and (
        source_span_pct < 20.0 or unique_window_ratio < 0.25
    )
    gap_budget_sec = max(90.0, total_duration_sec * 0.20) if total_duration_sec > 0 else 90.0
    ending_gap_fail = total_duration_sec > 0 and (
        max_source_gap_sec > gap_budget_sec or source_end_gap_sec > gap_budget_sec
    )
    if is_directive_path:
        is_degraded = coverage_pct < threshold_pct
    else:
        is_degraded = coverage_pct < threshold_pct or diversity_fail or ending_gap_fail
    return metrics, is_degraded


def _is_bridge_candidate(shot: JsonDict) -> bool:
    match_details = shot.get("match_details")
    if not isinstance(match_details, dict):
        return False
    return bool(match_details.get("bridge_candidate"))


def _count_bridge_boundary_supports(shots: list[JsonDict]) -> int:
    supported_boundaries: set[str] = set()
    for shot in shots:
        match_details = shot.get("match_details")
        if not isinstance(match_details, dict):
            continue
        if not bool(match_details.get("bridge_candidate")):
            continue
        boundary = str(match_details.get("bridge_boundary", "")).strip()
        if boundary in {"head", "tail"}:
            supported_boundaries.add(boundary)
    return len(supported_boundaries)


def _has_usable_beat_supply(shots: list[JsonDict]) -> bool:
    beat_count = 0
    beat_duration_sec = 0.0
    for shot in shots:
        route = str(shot.get("route", "")).strip()
        match_details = shot.get("match_details")
        inherited = isinstance(match_details, dict) and bool(
            match_details.get("inherited_beat_candidate")
        )
        if route != "beat_anchor" and not inherited:
            continue
        beat_count += 1
        beat_duration_sec += max(
            0.0, _as_float(shot.get("out_point")) - _as_float(shot.get("in_point"))
        )
    return beat_count >= 2 or beat_duration_sec >= 2.0


def _as_list_of_dicts(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    result: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


def _as_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0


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
