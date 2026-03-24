from __future__ import annotations

# Author: Jimi

import logging

JsonDict = dict[str, object]

_PRECISION_TOLERANCE = 0.1


def apply_rhythm_adjustments(
    *,
    video_clips: list[JsonDict],
    chapters: list[JsonDict],
    narration_clips: list[JsonDict],
    min_shot_duration_sec: float,
    max_shot_duration_sec: float,
    proxy_duration_sec: float,
    segments: list[JsonDict],
    shot_plan: JsonDict,
    logger: logging.Logger,
) -> tuple[list[str], bool]:
    _ = min_shot_duration_sec
    _ = max_shot_duration_sec
    _ = segments
    _ = shot_plan
    warnings: list[str] = []
    needs_review = False

    _ = chapters

    narration_offset_map: dict[str, float] = {}
    for nc in narration_clips:
        anchor = str(nc.get("narration_anchor", ""))
        if anchor and anchor not in narration_offset_map:
            narration_offset_map[anchor] = _as_float(nc.get("timeline_start"))

    narration_seg_dur: dict[str, float] = {}
    for nc in narration_clips:
        anchor = str(nc.get("narration_anchor", ""))
        dur = _as_float(nc.get("timeline_end")) - _as_float(nc.get("timeline_start"))
        if anchor:
            narration_seg_dur[anchor] = narration_seg_dur.get(anchor, 0.0) + dur

    segments_clips: dict[str, list[JsonDict]] = {}
    for clip in video_clips:
        anchor = str(clip.get("narration_anchor", ""))
        if anchor not in segments_clips:
            segments_clips[anchor] = []
        segments_clips[anchor].append(clip)

    for anchor, seg_clips in segments_clips.items():
        if not seg_clips:
            continue

        effective_min = 0.5

        for clip in seg_clips:
            source_dur = _as_float(clip.get("out_point")) - _as_float(clip.get("in_point"))
            fallback_dur = _as_float(clip.get("timeline_end")) - _as_float(
                clip.get("timeline_start")
            )
            target_dur = _as_float(clip.get("target_duration_sec"))
            if target_dur <= 0.0:
                target_dur = fallback_dur

            duration_cap = source_dur if source_dur > 0.0 else max(effective_min, fallback_dur)
            new_dur = max(effective_min, target_dur)
            new_dur = min(new_dur, duration_cap)
            adj_dur = round(new_dur, 3)
            clip["_adjusted_duration"] = adj_dur
            clip["_duration_cap_sec"] = round(duration_cap, 3)
            start = _as_float(clip.get("timeline_start"))
            clip["timeline_end"] = round(start + adj_dur, 3)
            in_pt = _as_float(clip.get("in_point"))
            clip["out_point"] = round(in_pt + adj_dur, 3)

        _realign_segment_clips(seg_clips)

        narration_dur = narration_seg_dur.get(anchor, 0.0)
        video_dur = sum(
            _as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start")) for c in seg_clips
        )
        delta = narration_dur - video_dur

        if abs(delta) > _PRECISION_TOLERANCE:
            w, nr = _redistribute_delta(
                clips=seg_clips,
                delta=delta,
                narration_dur=narration_dur,
                effective_min=effective_min,
                max_dur=0.0,
                proxy_duration_sec=proxy_duration_sec,
                anchor=anchor,
                logger=logger,
            )
            warnings.extend(w)
            if nr:
                needs_review = True

        for clip in seg_clips:
            out_pt = _as_float(clip.get("out_point"))
            if proxy_duration_sec > 0 and out_pt > proxy_duration_sec:
                clip["out_point"] = round(proxy_duration_sec, 3)

        seg_total = sum(
            _as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start")) for c in seg_clips
        )
        if narration_dur > 0 and abs(seg_total - narration_dur) > narration_dur * 0.5:
            msg = f"Segment {anchor}: adjustment > 50% of segment duration"
            warnings.append(msg)
            needs_review = True
            logger.warning(msg)

        expected_start = narration_offset_map.get(anchor)
        if expected_start is not None and seg_clips:
            before = _as_float(seg_clips[0].get("timeline_start"))
            _anchor_segment_to_narration(seg_clips, expected_start)
            after = _as_float(seg_clips[0].get("timeline_start"))
            if abs(before - after) > 0.001:
                logger.info(
                    "Segment %s: re-anchored %.3f -> %.3f (shift=%.3f)",
                    anchor,
                    before,
                    after,
                    after - before,
                )

    for clip in video_clips:
        _ = clip.pop("_adjusted_duration", None)
        _ = clip.pop("_duration_cap_sec", None)

    return warnings, needs_review


def _redistribute_delta(
    *,
    clips: list[JsonDict],
    delta: float,
    narration_dur: float,
    effective_min: float,
    max_dur: float,
    proxy_duration_sec: float,
    anchor: str,
    logger: logging.Logger,
) -> tuple[list[str], bool]:
    warnings: list[str] = []
    needs_review = False
    _ = narration_dur
    _ = proxy_duration_sec
    seg_total = sum(
        _as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start")) for c in clips
    )

    if seg_total <= 0:
        return warnings, needs_review

    if abs(delta) > seg_total * 0.5:
        message = (
            f"Segment {anchor}: remaining delta {delta:.3f}s > 50% of segment duration "
            + f"{seg_total:.3f}s, cannot converge"
        )
        raise ValueError(message)

    remaining = delta
    for clip in clips:
        if abs(remaining) <= _PRECISION_TOLERANCE:
            break
        cur_dur = _as_float(clip.get("timeline_end")) - _as_float(clip.get("timeline_start"))
        clip_cap = _as_float(clip.get("_duration_cap_sec"))
        local_max = clip_cap if clip_cap > 0.0 else max_dur
        weight = cur_dur / seg_total if seg_total > 0 else 1.0 / len(clips)
        adj = remaining * weight

        new_dur = cur_dur + adj
        if local_max > 0.0:
            clamped = max(effective_min, min(new_dur, local_max))
        else:
            clamped = max(effective_min, new_dur)
        actual_adj = clamped - cur_dur
        remaining -= actual_adj

        clip["timeline_end"] = round(_as_float(clip.get("timeline_start")) + clamped, 3)
        in_pt = _as_float(clip.get("in_point"))
        clip["out_point"] = round(in_pt + clamped, 3)

    if abs(remaining) > _PRECISION_TOLERANCE:
        relaxed_min = effective_min * 0.9
        relaxed_max = max_dur * 1.1
        for clip in clips:
            if abs(remaining) <= _PRECISION_TOLERANCE:
                break
            cur_dur = _as_float(clip.get("timeline_end")) - _as_float(clip.get("timeline_start"))
            clip_cap = _as_float(clip.get("_duration_cap_sec"))
            local_relaxed_max = clip_cap if clip_cap > 0.0 else relaxed_max
            share = remaining / len(clips)
            new_dur = max(relaxed_min, min(cur_dur + share, local_relaxed_max))
            actual_adj = new_dur - cur_dur
            remaining -= actual_adj
            clip["timeline_end"] = round(_as_float(clip.get("timeline_start")) + new_dur, 3)
            in_pt = _as_float(clip.get("in_point"))
            clip["out_point"] = round(in_pt + new_dur, 3)

    if abs(remaining) > _PRECISION_TOLERANCE and clips:
        last = clips[-1]
        cur_dur = _as_float(last.get("timeline_end")) - _as_float(last.get("timeline_start"))
        clip_cap = _as_float(last.get("_duration_cap_sec"))
        forced_dur = max(effective_min, cur_dur + remaining)
        if clip_cap > 0.0:
            forced_dur = min(forced_dur, clip_cap)
        last["timeline_end"] = round(_as_float(last.get("timeline_start")) + forced_dur, 3)
        in_pt = _as_float(last.get("in_point"))
        last["out_point"] = round(in_pt + forced_dur, 3)
        absorbed = forced_dur - cur_dur
        remaining -= absorbed
        logger.debug(
            "Segment %s: greedy absorption %.3fs by last clip (residual %.3fs)",
            anchor,
            absorbed,
            remaining,
        )

    _realign_segment_clips(clips)
    return warnings, needs_review


def _anchor_segment_to_narration(clips: list[JsonDict], narration_start: float) -> None:
    """Shift all clips so the first clip starts at narration_start. — Jimi"""
    if not clips:
        return
    actual_start = _as_float(clips[0].get("timeline_start"))
    shift = narration_start - actual_start
    if abs(shift) < 0.001:
        return
    for clip in clips:
        tl_start = _as_float(clip.get("timeline_start"))
        tl_end = _as_float(clip.get("timeline_end"))
        clip["timeline_start"] = round(tl_start + shift, 3)
        clip["timeline_end"] = round(tl_end + shift, 3)


def _realign_segment_clips(clips: list[JsonDict]) -> None:
    if not clips:
        return
    cursor = _as_float(clips[0].get("timeline_start"))
    for clip in clips:
        dur = _as_float(clip.get("timeline_end")) - _as_float(clip.get("timeline_start"))
        clip["timeline_start"] = round(cursor, 3)
        clip["timeline_end"] = round(cursor + dur, 3)
        cursor = round(cursor + dur, 3)


def _as_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0
