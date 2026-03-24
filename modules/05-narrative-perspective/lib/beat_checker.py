from __future__ import annotations

import math
from dataclasses import dataclass
from typing import cast

from .templates import VALID_BEAT_TYPES, VALID_EMOTION_TAGS

JsonDict = dict[str, object]

# Author: Jimi


@dataclass(frozen=True, slots=True)
class BeatCheckResult:
    valid_markers: list[JsonDict]
    invalid_markers: list[JsonDict]
    all_valid: bool


def check_beat_markers(
    markers: list[JsonDict],
    sequence_ids: frozenset[str],
    total_duration_sec: float,
) -> BeatCheckResult:
    valid_markers: list[JsonDict] = []
    invalid_markers: list[JsonDict] = []

    for marker in markers:
        if _is_marker_valid(
            marker=marker,
            sequence_ids=sequence_ids,
            total_duration_sec=total_duration_sec,
        ):
            valid_markers.append(marker)
            continue
        invalid_markers.append(marker)

    return BeatCheckResult(
        valid_markers=valid_markers,
        invalid_markers=invalid_markers,
        all_valid=len(invalid_markers) == 0,
    )


def generate_fallback_markers(sequences: list[JsonDict]) -> list[JsonDict]:
    if len(sequences) == 0:
        return []

    first_id = _sequence_id(sequences[0])
    climax_index = min(len(sequences) - 1, int(math.floor(len(sequences) * 0.75)))
    climax_id = _sequence_id(sequences[climax_index])
    close_id = _sequence_id(sequences[-1])

    return [
        _fallback_marker(beat_type="hook", sequence_id=first_id, emotion_tag="tension"),
        _fallback_marker(beat_type="climax", sequence_id=climax_id, emotion_tag="climax"),
        _fallback_marker(beat_type="close", sequence_id=close_id, emotion_tag="calm"),
    ]


def _is_marker_valid(
    *, marker: JsonDict, sequence_ids: frozenset[str], total_duration_sec: float
) -> bool:
    beat_type = _as_str(marker.get("beat_type"), default="")
    emotion_tag = _as_str(marker.get("emotion_tag"), default="")
    if beat_type not in VALID_BEAT_TYPES or emotion_tag not in VALID_EMOTION_TAGS:
        return False

    intent = _as_str(marker.get("intent"), default="").strip()
    if len(intent) < 10:
        return False

    sequence_id = marker.get("sequence_id")
    _ = _is_valid_time_range(marker.get("time_range"), total_duration_sec=total_duration_sec)
    has_valid_sequence_id = isinstance(sequence_id, str) and sequence_id in sequence_ids

    return has_valid_sequence_id


def _is_valid_time_range(value: object, *, total_duration_sec: float) -> bool:
    if not isinstance(value, dict):
        return False
    raw_range = cast(dict[str, object], value)
    start = _as_float(raw_range.get("start"), default=-1.0)
    end = _as_float(raw_range.get("end"), default=-1.0)
    return start >= 0 and end > start and end <= total_duration_sec


def _sequence_id(sequence: JsonDict) -> str:
    sequence_id = _as_str(sequence.get("id"), default="")
    if sequence_id:
        return sequence_id
    return "unknown_sequence"


def _fallback_marker(*, beat_type: str, sequence_id: str, emotion_tag: str) -> JsonDict:
    return {
        "beat_type": beat_type,
        "sequence_id": sequence_id,
        "time_range": None,
        "intent": f"[auto-generated fallback] {beat_type} at {sequence_id}",
        "emotion_tag": emotion_tag,
    }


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
