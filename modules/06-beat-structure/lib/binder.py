from __future__ import annotations

# Author: Jimi

from dataclasses import dataclass
from typing import cast

JsonDict = dict[str, object]


@dataclass(frozen=True, slots=True)
class BindingResult:
    valid_chapters: list[int]
    invalid_chapters: list[int]
    all_valid: bool
    coverage_pct: float
    covered_sequence_ids: frozenset[str]
    warnings: list[str]


@dataclass(frozen=True, slots=True)
class ForeshadowResult:
    complete_pairs: list[JsonDict]
    orphaned_foreshadows: list[str]
    all_complete: bool
    warnings: list[str]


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


def _as_int(value: object, *, default: int) -> int:
    if isinstance(value, bool):
        return default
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


def _as_list(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    source = cast(list[object], value)
    result: list[JsonDict] = []
    for item in source:
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


def _as_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    source = cast(list[object], value)
    result: list[str] = []
    for item in source:
        if isinstance(item, str):
            result.append(item)
    return result


def _validate_time_range(*, time_range: object, total_duration_sec: float) -> bool:
    if not isinstance(time_range, dict):
        return False
    time_range_dict = cast(JsonDict, time_range)
    start_sec = _as_float(time_range_dict.get("start"), default=-1.0)
    end_sec = _as_float(time_range_dict.get("end"), default=-1.0)
    if start_sec < 0.0 or end_sec < 0.0:
        return False
    if start_sec >= end_sec:
        return False
    return end_sec <= total_duration_sec


def _extract_pair(*, chapter: JsonDict) -> JsonDict | None:
    pair = chapter.get("foreshadow_payoff")
    if isinstance(pair, dict):
        return cast(JsonDict, pair)
    return None


def _chapter_id(*, chapter: JsonDict, index: int) -> str:
    default_id = f"ch_{index + 1:03d}"
    return _as_str(chapter.get("chapter_id"), default=default_id)


def _chapter_section_name(*, chapter: JsonDict) -> str:
    tags = _as_str_list(chapter.get("chapter_tags"))
    if tags:
        return tags[0].strip().lower()
    section_name = _as_str(chapter.get("section_name"), default="")
    if section_name:
        return section_name.strip().lower()
    return ""


def _chunk_bounds(*, total: int, parts: int, index: int) -> tuple[int, int]:
    total = _as_int(total, default=0)
    parts = _as_int(parts, default=0)
    index = _as_int(index, default=0)
    if parts <= 0:
        return (0, 0)
    base = total // parts
    remainder = total % parts
    start = index * base + min(index, remainder)
    end = start + base + (1 if index < remainder else 0)
    return (start, end)


def validate_bindings(
    *,
    chapters: list[JsonDict],
    sequence_ids: frozenset[str],
    total_duration_sec: float,
) -> BindingResult:
    valid_chapters: list[int] = []
    invalid_chapters: list[int] = []
    warnings: list[str] = []
    covered_sequence_ids: set[str] = set()

    for index, chapter in enumerate(chapters):
        raw_seq_ids = chapter.get("sequence_id_range")
        raw_seq_ids_list: list[object] = (
            cast(list[object], raw_seq_ids) if isinstance(raw_seq_ids, list) else []
        )
        seq_ids = _as_str_list(cast(object, raw_seq_ids))
        non_empty_seq_range = len(raw_seq_ids_list) > 0
        valid_seq_ids = [seq_id for seq_id in seq_ids if seq_id in sequence_ids]
        invalid_seq_ids = [seq_id for seq_id in seq_ids if seq_id not in sequence_ids]
        sequence_valid = non_empty_seq_range and len(valid_seq_ids) == len(seq_ids)

        if invalid_seq_ids:
            warnings.append(
                f"chapter[{index}] has unknown sequence IDs: {', '.join(invalid_seq_ids)}"
            )

        time_range = chapter.get("time_range")
        time_valid = _validate_time_range(
            time_range=time_range,
            total_duration_sec=total_duration_sec,
        )

        chapter_valid = sequence_valid or time_valid
        if chapter_valid:
            valid_chapters.append(index)
            covered_sequence_ids.update(valid_seq_ids)
        else:
            invalid_chapters.append(index)
            if not non_empty_seq_range and time_range is None:
                warnings.append(f"chapter[{index}] missing both sequence_id_range and time_range")
            elif non_empty_seq_range and not sequence_valid and not time_valid:
                warnings.append(f"chapter[{index}] has invalid sequence_id_range and time_range")
            elif not time_valid and isinstance(time_range, dict):
                warnings.append(f"chapter[{index}] has invalid time_range")

    total_sequences = len(sequence_ids)
    if total_sequences <= 0:
        coverage_pct = 100.0
    else:
        coverage_pct = (len(covered_sequence_ids) / total_sequences) * 100.0

    if coverage_pct < 90.0:
        warnings.append(f"sequence coverage is low: {coverage_pct:.2f}% (< 90.00%)")

    return BindingResult(
        valid_chapters=valid_chapters,
        invalid_chapters=invalid_chapters,
        all_valid=len(invalid_chapters) == 0,
        coverage_pct=coverage_pct,
        covered_sequence_ids=frozenset(covered_sequence_ids),
        warnings=warnings,
    )


def validate_foreshadow_pairs(
    *,
    chapters: list[JsonDict],
) -> ForeshadowResult:
    grouped: dict[str, dict[str, tuple[int, str, str] | list[tuple[int, str, str]]]] = {}
    warnings: list[str] = []
    complete_pairs: list[JsonDict] = []
    orphaned: list[str] = []

    normalized_chapters = _as_list(chapters)

    for index, chapter in enumerate(normalized_chapters):
        pair = _extract_pair(chapter=chapter)
        if pair is None:
            continue

        pair_id = _as_str(pair.get("pair_id"), default="").strip()
        if not pair_id:
            warnings.append(f"chapter[{index}] has foreshadow_payoff without pair_id")
            continue

        pair_type = _as_str(pair.get("type"), default="").strip().lower()
        if pair_type not in {"foreshadow", "payoff"}:
            warnings.append(
                f"pair '{pair_id}' in chapter[{index}] has invalid type '{pair_type or 'missing'}'"
            )
            continue

        description = _as_str(pair.get("description"), default="").strip()
        chapter_id = _chapter_id(chapter=chapter, index=index)

        entry = grouped.setdefault(
            pair_id,
            {
                "foreshadow": [],
                "payoff": [],
            },
        )
        cast_list = cast(list[tuple[int, str, str]], entry[pair_type])
        cast_list.append((index, chapter_id, description))

    for pair_id in sorted(grouped.keys()):
        entry = grouped[pair_id]
        foreshadows = entry.get("foreshadow")
        payoffs = entry.get("payoff")

        f_list = foreshadows if isinstance(foreshadows, list) else []
        p_list = payoffs if isinstance(payoffs, list) else []

        if len(f_list) != 1 or len(p_list) != 1:
            orphaned.append(pair_id)
            warnings.append(f"pair '{pair_id}' must contain exactly one foreshadow and one payoff")
            continue

        f_index, f_chapter_id, f_description = f_list[0]
        p_index, p_chapter_id, p_description = p_list[0]

        if f_index >= p_index:
            orphaned.append(pair_id)
            warnings.append(f"pair '{pair_id}' has foreshadow after payoff (chapter order invalid)")
            continue

        description = f_description or p_description
        complete_pairs.append(
            {
                "pair_id": pair_id,
                "foreshadow_chapter_id": f_chapter_id,
                "payoff_chapter_id": p_chapter_id,
                "description": description,
            }
        )

    return ForeshadowResult(
        complete_pairs=complete_pairs,
        orphaned_foreshadows=orphaned,
        all_complete=len(orphaned) == 0,
        warnings=warnings,
    )


def repair_bindings(
    *,
    chapters: list[JsonDict],
    sequences: list[JsonDict],
    total_duration_sec: float,
) -> list[JsonDict]:
    known_sequence_ids = {_as_str(sequence.get("id"), default="") for sequence in sequences}
    known_sequence_ids.discard("")

    for chapter in chapters:
        raw_seq_ids = chapter.get("sequence_id_range")
        raw_seq_ids_list: list[object] = (
            cast(list[object], raw_seq_ids) if isinstance(raw_seq_ids, list) else []
        )
        seq_ids = _as_str_list(cast(object, raw_seq_ids))
        non_empty_seq_range = len(raw_seq_ids_list) > 0
        cleaned_seq_ids = [seq_id for seq_id in seq_ids if seq_id in known_sequence_ids]
        sequence_valid = non_empty_seq_range and len(cleaned_seq_ids) == len(seq_ids)

        time_range = chapter.get("time_range")
        time_valid = _validate_time_range(
            time_range=time_range,
            total_duration_sec=total_duration_sec,
        )

        chapter_valid = sequence_valid or time_valid
        if chapter_valid:
            continue

        chapter["sequence_id_range"] = cleaned_seq_ids

        if not isinstance(time_range, dict):
            continue

        time_range_dict = cast(JsonDict, time_range)
        start_sec = _as_float(time_range_dict.get("start"), default=-1.0)
        end_sec = _as_float(time_range_dict.get("end"), default=-1.0)
        if start_sec < 0.0 or end_sec < 0.0 or start_sec >= end_sec:
            continue

        derived_seq_ids: list[str] = []
        for sequence in sequences:
            seq_id = _as_str(sequence.get("id"), default="")
            seq_start = _as_float(sequence.get("start_sec"), default=-1.0)
            seq_end = _as_float(sequence.get("end_sec"), default=-1.0)
            if not seq_id or seq_start < 0.0 or seq_end < 0.0:
                continue
            if seq_start >= start_sec and seq_end <= end_sec:
                derived_seq_ids.append(seq_id)

        chapter["sequence_id_range"] = derived_seq_ids

    return chapters


def remove_orphaned_foreshadows(
    *,
    chapters: list[JsonDict],
    orphaned_pair_ids: list[str],
) -> None:
    orphaned_set = set(orphaned_pair_ids)
    if not orphaned_set:
        return

    for chapter in chapters:
        pair = chapter.get("foreshadow_payoff")
        if not isinstance(pair, dict):
            continue
        pair_dict = cast(JsonDict, pair)
        pair_id = _as_str(pair_dict.get("pair_id"), default="")
        if pair_id in orphaned_set:
            chapter["foreshadow_payoff"] = None


def generate_fallback_beat_sheet(
    *,
    section_budgets: list[JsonDict],
    sequences: list[JsonDict],
    words_per_sec: float,
    target_duration_sec: float,
) -> JsonDict:
    _ = target_duration_sec
    chapters: list[JsonDict] = []
    normalized_sections = _as_list(section_budgets)
    chapter_count = len(normalized_sections)

    for index, section in enumerate(normalized_sections):
        section_name = _as_str(section.get("section_name"), default=f"section_{index + 1}")
        budget_duration = _as_float(section.get("target_duration_sec"), default=0.0)
        start_idx, end_idx = _chunk_bounds(
            total=len(sequences),
            parts=chapter_count if chapter_count > 0 else 1,
            index=index,
        )
        assigned_sequences = sequences[start_idx:end_idx]
        seq_ids = [
            _as_str(sequence.get("id"), default="")
            for sequence in assigned_sequences
            if _as_str(sequence.get("id"), default="")
        ]

        if assigned_sequences:
            first_seq = assigned_sequences[0]
            last_seq = assigned_sequences[-1]
            time_range: JsonDict | None = {
                "start": _as_float(first_seq.get("start_sec"), default=0.0),
                "end": _as_float(last_seq.get("end_sec"), default=0.0),
            }
        else:
            time_range = None

        if index == 0:
            beat_marker_refs = ["hook"]
            emotion_arc = "tension"
        elif index == chapter_count - 1:
            beat_marker_refs = ["close"]
            emotion_arc = "calm"
        else:
            beat_marker_refs = ["escalation"]
            emotion_arc = "tension"

        chapter: JsonDict = {
            "chapter_id": f"ch_{index + 1:03d}",
            "chapter_label": f"[auto] {section_name}",
            "target_duration_sec": budget_duration,
            "target_words": round(budget_duration * words_per_sec),
            "segment_goal": (
                f"[auto-generated] {section_name} segment covering "
                f"{len(assigned_sequences)} sequences"
            ),
            "sequence_id_range": seq_ids,
            "time_range": time_range,
            "beat_marker_refs": beat_marker_refs,
            "foreshadow_payoff": None,
            "chapter_tags": [section_name],
            "emotion_arc": emotion_arc,
        }
        chapters.append(chapter)

    return {
        "chapters": chapters,
        "foreshadow_payoff_pairs": [],
    }


def compress_durations(
    *,
    chapters: list[JsonDict],
    target_duration_sec: float,
    words_per_sec: float,
    compressible_sections: frozenset[str],
    protected_sections: frozenset[str],
) -> None:
    if target_duration_sec <= 0.0:
        return

    actual_total = sum(
        _as_float(chapter.get("target_duration_sec"), default=0.0) for chapter in chapters
    )
    if actual_total <= 0.0:
        return

    deviation = abs(actual_total - target_duration_sec) / target_duration_sec
    if deviation <= 0.2:
        return

    protected_total = 0.0
    compressible_total = 0.0
    fixed_total = 0.0

    for chapter in chapters:
        section_name = _chapter_section_name(chapter=chapter)
        duration = _as_float(chapter.get("target_duration_sec"), default=0.0)
        if section_name in protected_sections:
            protected_total += duration
        elif section_name in compressible_sections:
            compressible_total += duration
        else:
            fixed_total += duration

    if compressible_total <= 0.0:
        return

    adjustable_target = target_duration_sec - protected_total - fixed_total
    if adjustable_target < 0.0:
        adjusted_scale = 0.0
    else:
        adjusted_scale = adjustable_target / compressible_total

    for chapter in chapters:
        section_name = _chapter_section_name(chapter=chapter)
        if section_name in protected_sections:
            continue
        if section_name not in compressible_sections:
            continue

        old_duration = _as_float(chapter.get("target_duration_sec"), default=0.0)
        new_duration = max(0.0, old_duration * adjusted_scale)
        chapter["target_duration_sec"] = new_duration
        chapter["target_words"] = round(new_duration * words_per_sec)
