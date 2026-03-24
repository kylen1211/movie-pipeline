from __future__ import annotations

# Author: Jimi

import logging
from typing import cast

JsonDict = dict[str, object]


def assign_transitions(
    *,
    video_clips: list[JsonDict],
    chapters: list[JsonDict],
    narration_clips: list[JsonDict],
    script_segments: list[JsonDict],
    logger: logging.Logger,
) -> JsonDict:
    _ = chapters
    _ = narration_clips
    if not video_clips:
        return {
            "total": 0,
            "from_script_hint": 0,
            "from_segment_entry": 0,
            "from_default": 0,
            "default_pct": 0.0,
        }

    hint_index = _build_transition_hint_index(script_segments)
    segment_lookup: dict[str, JsonDict] = {
        str(seg.get("id", "")).strip(): seg
        for seg in script_segments
        if str(seg.get("id", "")).strip()
    }
    from_script_hint = 0
    from_segment_entry = 0
    from_default = 0
    total = 0

    for i, clip in enumerate(video_clips):
        if i == 0:
            seg_id = str(clip.get("narration_anchor", ""))
            seg_data = segment_lookup.get(seg_id)
            entry_trans = (
                cast(JsonDict, seg_data["segment_entry_transition"])
                if seg_data and isinstance(seg_data.get("segment_entry_transition"), dict)
                else None
            )
            if entry_trans:
                clip["transition"] = {
                    "type": str(entry_trans.get("type", "cut")),
                    "duration": _as_float(entry_trans.get("duration")) or 0.5,
                }
                clip["transition_source"] = "segment_entry"
                from_segment_entry += 1
            else:
                clip["transition"] = {"type": "cut", "duration": 0.0}
                clip["transition_source"] = "initial"
            continue

        prev_clip = video_clips[i - 1]
        prev_anchor = str(prev_clip.get("narration_anchor", ""))
        curr_anchor = str(clip.get("narration_anchor", ""))
        prev_shot_index = _as_int(prev_clip.get("segment_shot_index"), default=-1)
        curr_shot_index = _as_int(clip.get("segment_shot_index"), default=-1)

        same_shot_continuation = (
            prev_anchor == curr_anchor
            and prev_shot_index >= 0
            and curr_shot_index >= 0
            and prev_shot_index == curr_shot_index
        )
        if same_shot_continuation:
            clip["transition"] = {"type": "cut", "duration": 0.0}
            clip["transition_source"] = "intra_shot"
            continue

        total += 1
        hinted_type = _get_transition_hint_type(
            hint_index=hint_index,
            segment_id=prev_anchor,
            after_shot_index=prev_shot_index,
        )
        if hinted_type:
            effective_type = hinted_type
            if effective_type == "cut" and curr_anchor != prev_anchor:
                effective_type = "dissolve"
            clip["transition"] = _transition_payload(effective_type)
            clip["transition_source"] = "script_hint"
            from_script_hint += 1
            continue

        if curr_anchor and curr_anchor != prev_anchor:
            seg_data = segment_lookup.get(curr_anchor)
            entry_trans = (
                cast(JsonDict, seg_data["segment_entry_transition"])
                if seg_data and isinstance(seg_data.get("segment_entry_transition"), dict)
                else None
            )
            if entry_trans:
                clip["transition"] = {
                    "type": str(entry_trans.get("type", "cut")),
                    "duration": _as_float(entry_trans.get("duration")) or 0.5,
                }
                clip["transition_source"] = "segment_entry"
                from_segment_entry += 1
                continue

        clip["transition"] = {"type": "dissolve", "duration": 0.3}
        clip["transition_source"] = "default"
        from_default += 1

    _apply_dissolve_overlap(video_clips, logger=logger)
    default_pct = round(from_default / total * 100.0, 3) if total > 0 else 0.0
    return {
        "total": total,
        "from_script_hint": from_script_hint,
        "from_segment_entry": from_segment_entry,
        "from_default": from_default,
        "default_pct": default_pct,
    }


_HINT_TYPE_MAP: dict[str, str] = {
    "cut": "cut",
    "dissolve": "dissolve",
    "cross_dissolve": "dissolve",
    "crossfade": "dissolve",
    "fade_in": "fade_in",
    "fade_out": "fade_out",
    "fade": "fade_out",
    "wipe": "dissolve",
    "match_cut": "dissolve",
    "j_cut": "cut",
    "l_cut": "cut",
    "jump_cut": "cut",
    "smash_cut": "cut",
    "dip_to_black": "fade_out",
    "dip_to_white": "fade_out",
}


def _normalize_hint_type(raw_type: str) -> str | None:
    key = raw_type.lower().strip().replace("-", "_").replace(" ", "_")
    return _HINT_TYPE_MAP.get(key)


def _build_transition_hint_index(script_segments: list[JsonDict]) -> dict[str, dict[int, str]]:
    result: dict[str, dict[int, str]] = {}
    for segment in script_segments:
        seg_id = str(segment.get("id", "")).strip()
        if not seg_id:
            continue
        hints_raw = segment.get("transition_hints")
        if not isinstance(hints_raw, list):
            continue
        seg_map: dict[int, str] = {}
        for hint in cast(list[JsonDict], hints_raw):
            idx = _as_int(hint.get("after_shot_index"), default=-1)
            raw_type = str(hint.get("type", "")).strip()
            mapped = _normalize_hint_type(raw_type)
            if idx < 0 or mapped is None:
                continue
            seg_map[idx] = mapped
        if seg_map:
            result[seg_id] = seg_map
    return result


def _get_transition_hint_type(
    *,
    hint_index: dict[str, dict[int, str]],
    segment_id: str,
    after_shot_index: int,
) -> str | None:
    if not segment_id or after_shot_index < 0:
        return None
    seg_map = hint_index.get(segment_id)
    if not seg_map:
        return None
    return seg_map.get(after_shot_index)


def _transition_payload(transition_type: str) -> JsonDict:
    if transition_type == "dissolve":
        return {"type": "dissolve", "duration": 0.3}
    if transition_type == "fade_in":
        return {"type": "fade_in", "duration": 0.2}
    if transition_type == "fade_out":
        return {"type": "fade_out", "duration": 0.3}
    return {"type": "cut", "duration": 0.0}


def _apply_dissolve_overlap(
    video_clips: list[JsonDict],
    *,
    logger: logging.Logger,
) -> None:
    for i in range(1, len(video_clips)):
        clip = video_clips[i]
        transition = clip.get("transition")
        if not isinstance(transition, dict):
            continue
        transition_dict = cast(JsonDict, transition)

        t_type = str(transition_dict.get("type", "cut"))
        t_duration = _as_float(transition_dict.get("duration"))
        t_source = str(clip.get("transition_source", ""))

        if t_type != "dissolve" or t_duration <= 0.0:
            continue
        if t_source == "script_hint":
            continue

        prev_clip = video_clips[i - 1]
        prev_remaining = _as_float(prev_clip.get("timeline_end")) - _as_float(
            prev_clip.get("timeline_start")
        )
        cur_source_dur = _as_float(clip.get("out_point")) - _as_float(clip.get("in_point"))

        if prev_remaining < t_duration or cur_source_dur < t_duration:
            logger.warning("Dissolve at clip %d degraded to cut: insufficient duration", i)
            clip["transition"] = {"type": "cut", "duration": 0.0}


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


def _as_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0
