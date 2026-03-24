from __future__ import annotations

# Author: Jimi

JsonDict = dict[str, object]


def _to_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _to_str(value: object, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _round3(value: float) -> float:
    return round(value, 3)


def _build_sequence(
    shot_group: list[JsonDict],
    *,
    dialogue_summary: str,
    has_dialogue: bool,
    merge_reason: str,
    merge_confidence: float,
) -> JsonDict:
    start_sec = _to_float(shot_group[0].get("start_sec"))
    end_sec = _to_float(shot_group[-1].get("end_sec"))
    duration_sec = max(0.0, end_sec - start_sec)

    shot_ids: list[str] = []
    for shot in shot_group:
        shot_id = _to_str(shot.get("id"), "")
        if shot_id:
            shot_ids.append(shot_id)

    return {
        "id": "",
        "start_sec": _round3(start_sec),
        "end_sec": _round3(end_sec),
        "duration_sec": _round3(duration_sec),
        "shot_ids": shot_ids,
        "shot_count": len(shot_group),
        "dialogue_summary": dialogue_summary,
        "has_dialogue": has_dialogue,
        "merge_reason": merge_reason,
        "merge_confidence": _round3(merge_confidence),
    }


def build_dialogue_blocks(segments: list[JsonDict], gap_sec: float) -> list[JsonDict]:
    """
    Merge ASR segments with gap < gap_sec into dialogue blocks.
    Each block: {"start_sec": float, "end_sec": float, "text": str, "avg_confidence": float}
    Input segments have: start_sec, end_sec, text, confidence
    Sort by start_sec first.
    """
    if not segments:
        return []

    sorted_segments = sorted(segments, key=lambda seg: _to_float(seg.get("start_sec")))

    blocks: list[JsonDict] = []
    current_start = _to_float(sorted_segments[0].get("start_sec"))
    current_end = _to_float(sorted_segments[0].get("end_sec"))
    current_texts = [_to_str(sorted_segments[0].get("text")).strip()]
    current_conf_sum = _to_float(sorted_segments[0].get("confidence"))
    current_count = 1

    for segment in sorted_segments[1:]:
        seg_start = _to_float(segment.get("start_sec"))
        seg_end = _to_float(segment.get("end_sec"))
        seg_text = _to_str(segment.get("text")).strip()
        seg_conf = _to_float(segment.get("confidence"))

        gap = seg_start - current_end
        if gap < gap_sec:
            current_end = max(current_end, seg_end)
            current_texts.append(seg_text)
            current_conf_sum += seg_conf
            current_count += 1
            continue

        block_text = " ".join(text for text in current_texts if text)
        avg_confidence = current_conf_sum / current_count if current_count else 0.0
        blocks.append(
            {
                "start_sec": _round3(current_start),
                "end_sec": _round3(current_end),
                "text": block_text,
                "avg_confidence": _round3(avg_confidence),
            }
        )

        current_start = seg_start
        current_end = seg_end
        current_texts = [seg_text]
        current_conf_sum = seg_conf
        current_count = 1

    block_text = " ".join(text for text in current_texts if text)
    avg_confidence = current_conf_sum / current_count if current_count else 0.0
    blocks.append(
        {
            "start_sec": _round3(current_start),
            "end_sec": _round3(current_end),
            "text": block_text,
            "avg_confidence": _round3(avg_confidence),
        }
    )

    return blocks


def merge_shots_to_sequences(
    shots: list[JsonDict],
    dialogue_blocks: list[JsonDict],
    *,
    time_window_sec: float,
) -> list[JsonDict]:
    """
    3-pass merge algorithm:
    Pass 1 (dialogue_anchor): For each dialogue block, find overlapping shots
      (shot.start_sec < block.end_sec AND shot.end_sec > block.start_sec).
      Group consecutive overlapping shots into one sequence.
      merge_reason="dialogue_anchor", merge_confidence=block.avg_confidence,
      dialogue_summary=block.text, has_dialogue=True

    Pass 2 (time_window): For remaining unmerged shots, if gap to previous
      unmerged shot < time_window_sec, merge them.
      merge_reason="time_window", merge_confidence=0.75,
      has_dialogue=False, dialogue_summary=""

    Pass 3 (no_merge): Each remaining shot becomes its own sequence.
      merge_reason="no_merge", merge_confidence=1.0,
      has_dialogue=False, dialogue_summary=""

    Output sequences sorted by start_sec, numbered seq_001, seq_002, ...
    Each sequence dict:
    {
      "id": "seq_001",
      "start_sec": float,
      "end_sec": float,
      "duration_sec": float,
      "shot_ids": ["shot_0001", ...],
      "shot_count": int,
      "dialogue_summary": str,
      "has_dialogue": bool,
      "merge_reason": str,  # "dialogue_anchor" | "time_window" | "no_merge"
      "merge_confidence": float,
    }
    """
    if not shots:
        return []

    sorted_shots = sorted(shots, key=lambda shot: _to_float(shot.get("start_sec")))
    merged_indices: set[int] = set()
    sequences: list[JsonDict] = []

    for block in dialogue_blocks:
        block_start = _to_float(block.get("start_sec"))
        block_end = _to_float(block.get("end_sec"))
        block_text = _to_str(block.get("text"), "")
        block_conf = _to_float(block.get("avg_confidence"))

        overlapping_indices: list[int] = []
        for idx, shot in enumerate(sorted_shots):
            if idx in merged_indices:
                continue
            shot_start = _to_float(shot.get("start_sec"))
            shot_end = _to_float(shot.get("end_sec"))
            if shot_start < block_end and shot_end > block_start:
                overlapping_indices.append(idx)

        if not overlapping_indices:
            continue

        current_group: list[int] = [overlapping_indices[0]]
        for idx in overlapping_indices[1:]:
            if idx == current_group[-1] + 1:
                current_group.append(idx)
                continue

            shot_group = [sorted_shots[i] for i in current_group]
            sequences.append(
                _build_sequence(
                    shot_group,
                    dialogue_summary=block_text,
                    has_dialogue=True,
                    merge_reason="dialogue_anchor",
                    merge_confidence=block_conf,
                )
            )
            merged_indices.update(current_group)
            current_group = [idx]

        shot_group = [sorted_shots[i] for i in current_group]
        sequences.append(
            _build_sequence(
                shot_group,
                dialogue_summary=block_text,
                has_dialogue=True,
                merge_reason="dialogue_anchor",
                merge_confidence=block_conf,
            )
        )
        merged_indices.update(current_group)

    unmerged_indices = [idx for idx in range(len(sorted_shots)) if idx not in merged_indices]
    if unmerged_indices:
        candidate_group: list[int] = [unmerged_indices[0]]

        for idx in unmerged_indices[1:]:
            prev_idx = candidate_group[-1]
            prev_end = _to_float(sorted_shots[prev_idx].get("end_sec"))
            cur_start = _to_float(sorted_shots[idx].get("start_sec"))
            gap = cur_start - prev_end

            if gap < time_window_sec:
                candidate_group.append(idx)
                continue

            if len(candidate_group) >= 2:
                shot_group = [sorted_shots[i] for i in candidate_group]
                sequences.append(
                    _build_sequence(
                        shot_group,
                        dialogue_summary="",
                        has_dialogue=False,
                        merge_reason="time_window",
                        merge_confidence=0.75,
                    )
                )
                merged_indices.update(candidate_group)

            candidate_group = [idx]

        if len(candidate_group) >= 2:
            shot_group = [sorted_shots[i] for i in candidate_group]
            sequences.append(
                _build_sequence(
                    shot_group,
                    dialogue_summary="",
                    has_dialogue=False,
                    merge_reason="time_window",
                    merge_confidence=0.75,
                )
            )
            merged_indices.update(candidate_group)

    for idx, shot in enumerate(sorted_shots):
        if idx in merged_indices:
            continue
        sequences.append(
            _build_sequence(
                [shot],
                dialogue_summary="",
                has_dialogue=False,
                merge_reason="no_merge",
                merge_confidence=1.0,
            )
        )

    sequences.sort(key=lambda seq: _to_float(seq.get("start_sec")))
    for seq_index, sequence in enumerate(sequences, start=1):
        sequence["id"] = f"seq_{seq_index:03d}"

    return sequences
