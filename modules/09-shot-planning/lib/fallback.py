from __future__ import annotations

from typing import cast

from .anchor import ShotCandidate

JsonDict = dict[str, object]


def distribute_by_timeline(
    segment_index: int,
    total_segments: int,
    sequences: list[JsonDict],
    total_duration_sec: float,
) -> list[ShotCandidate]:
    if total_segments <= 0 or total_duration_sec <= 0:
        return []

    window_start = (float(segment_index) / float(total_segments)) * total_duration_sec
    window_end = (float(segment_index + 1) / float(total_segments)) * total_duration_sec

    shots = _collect_shots(sequences)
    if not shots:
        return []

    selected = [
        shot
        for shot in shots
        if _as_float(shot.get("start_sec")) < window_end
        and _as_float(shot.get("end_sec")) > window_start
    ]

    if not selected:
        target_mid = (window_start + window_end) / 2.0
        selected = [
            min(
                shots,
                key=lambda shot: abs(
                    ((_as_float(shot.get("start_sec")) + _as_float(shot.get("end_sec"))) / 2.0)
                    - target_mid
                ),
            )
        ]

    result: list[ShotCandidate] = []
    for shot in selected:
        start_sec = _as_float(shot.get("start_sec"))
        end_sec = _as_float(shot.get("end_sec"))
        if end_sec <= start_sec:
            continue
        result.append(
            ShotCandidate(
                shot_id=str(shot.get("id", "")),
                sequence_id=str(shot.get("sequence_id", "")),
                in_point=start_sec,
                out_point=end_sec,
                confidence=0.1,
                route="fallback_timeline",
                match_details={
                    "window_start_sec": round(window_start, 3),
                    "window_end_sec": round(window_end, 3),
                },
                fallback_type="timeline_uniform",
                original_sequence_id=str(shot.get("sequence_id", "")),
                target_duration_sec=max(0.0, end_sec - start_sec),
                source_verified=False,
                fallback_applied=True,
            )
        )
    result.sort(key=lambda item: (item.in_point, item.shot_id))
    return result


def _collect_shots(sequences: list[JsonDict]) -> list[JsonDict]:
    shots: list[JsonDict] = []
    for sequence in sequences:
        sequence_id = str(sequence.get("id", ""))
        raw_shots = sequence.get("shots")
        if not isinstance(raw_shots, list):
            continue
        for item in cast(list[object], raw_shots):
            if not isinstance(item, dict):
                continue
            shot = dict(cast(JsonDict, item))
            shot["sequence_id"] = sequence_id
            shots.append(shot)
    shots.sort(key=lambda item: (_as_float(item.get("start_sec")), str(item.get("id", ""))))
    return shots


def _as_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0
