from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

JsonDict = dict[str, object]

# Author: Jimi

_REQUIRED_CHAPTER_FIELDS = (
    "chapter_id",
    "chapter_label",
    "section",
    "target_duration_sec",
    "target_words",
    "segment_goal",
    "beat_marker_refs",
    "chapter_tags",
    "emotion_arc",
)
_VALID_EMOTION_ARCS = frozenset({"tension", "humor", "sadness", "calm", "climax", "awe"})
_VALID_BEAT_MARKER_REFS = frozenset({"hook", "escalation", "climax", "reveal", "payoff", "close"})
_PAIR_ID_PATTERN = re.compile(r"^fp_\d{3}$")


@dataclass(frozen=True, slots=True)
class RuleCheck:
    passed: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class ValidateResult:
    rule_checks: dict[str, RuleCheck]
    overall_passed: bool
    needs_review: bool
    warnings: list[str]
    auto_corrections: int


def validate_beat_sheet(
    *,
    data: JsonDict,
    valid_sections: frozenset[str],
    words_per_sec: float,
    target_duration_sec: float,
) -> ValidateResult:
    warnings: list[str] = []
    chapters = _as_list(data.get("chapters"))

    auto_corrections = _apply_target_words_consistency(
        chapters=chapters,
        words_per_sec=words_per_sec,
    )

    actual_duration_sec = sum(
        _as_float(chapter.get("target_duration_sec"), default=0.0) for chapter in chapters
    )
    if target_duration_sec > 0:
        duration_deviation_ratio = (
            abs(actual_duration_sec - target_duration_sec) / target_duration_sec
        )
        duration_deviation_pct = duration_deviation_ratio * 100.0
    else:
        duration_deviation_ratio = 0.0
        duration_deviation_pct = 0.0
        warnings.append("target_duration_sec must be greater than 0 for deviation check")

    total_words = sum(_as_int(chapter.get("target_words"), default=0) for chapter in chapters)
    total_chapters = len(chapters)

    data["actual_duration_sec"] = actual_duration_sec
    data["duration_deviation_pct"] = duration_deviation_pct
    data["total_words"] = total_words
    data["total_chapters"] = total_chapters

    rule_checks: dict[str, RuleCheck] = {}

    field_ok = _check_field_completeness(chapters=chapters)
    rule_checks["field_completeness"] = RuleCheck(
        passed=field_ok,
        reason=None if field_ok else "every chapter must include required non-empty fields",
    )

    chapter_count_ok = 3 <= total_chapters <= 8
    rule_checks["chapter_count"] = RuleCheck(
        passed=chapter_count_ok,
        reason=None if chapter_count_ok else "chapters count must be in [3, 8]",
    )

    duration_ok = target_duration_sec > 0 and duration_deviation_ratio <= 0.20
    rule_checks["duration_deviation"] = RuleCheck(
        passed=duration_ok,
        reason=None
        if duration_ok
        else "abs(sum(chapter.target_duration_sec)-target_duration_sec)/target_duration_sec must be <= 0.20",
    )

    segment_goal_ok = _check_segment_goal_length(chapters=chapters)
    rule_checks["segment_goal_length"] = RuleCheck(
        passed=segment_goal_ok,
        reason=None
        if segment_goal_ok
        else "every chapter.segment_goal must be at least 15 characters",
    )

    section_ok = _check_section_enum(chapters=chapters, valid_sections=valid_sections)
    rule_checks["section_enum"] = RuleCheck(
        passed=section_ok,
        reason=None if section_ok else "chapter.section must be one of valid_sections",
    )

    emotion_ok = _check_emotion_arc_enum(chapters=chapters)
    rule_checks["emotion_arc_enum"] = RuleCheck(
        passed=emotion_ok,
        reason=None if emotion_ok else "chapter.emotion_arc must be in allowed emotion arc set",
    )

    chapter_tags_ok = _check_chapter_tags_nonempty(chapters=chapters)
    rule_checks["chapter_tags_nonempty"] = RuleCheck(
        passed=chapter_tags_ok,
        reason=None if chapter_tags_ok else "chapter.chapter_tags must be a non-empty array",
    )

    beat_refs_ok = _check_beat_marker_refs_enum(chapters=chapters)
    rule_checks["beat_marker_refs_enum"] = RuleCheck(
        passed=beat_refs_ok,
        reason=None if beat_refs_ok else "chapter.beat_marker_refs contains invalid marker type",
    )

    chapter_id_ok = _check_chapter_id_uniqueness(chapters=chapters)
    rule_checks["chapter_id_uniqueness"] = RuleCheck(
        passed=chapter_id_ok,
        reason=None if chapter_id_ok else "chapter_id values must be unique",
    )

    pair_id_ok = _check_pair_id_format(chapters=chapters)
    rule_checks["pair_id_format"] = RuleCheck(
        passed=pair_id_ok,
        reason=None if pair_id_ok else "foreshadow_payoff.pair_id must match fp_NNN",
    )

    rule_checks["target_words_consistency"] = RuleCheck(passed=True)

    order_ok = _check_foreshadow_payoff_order(chapters=chapters)
    rule_checks["foreshadow_payoff_order"] = RuleCheck(
        passed=order_ok,
        reason=None
        if order_ok
        else "foreshadow chapter index must be less than matching payoff chapter index",
    )

    non_autofix_rule_names = (
        "field_completeness",
        "chapter_count",
        "duration_deviation",
        "segment_goal_length",
        "section_enum",
        "emotion_arc_enum",
        "chapter_tags_nonempty",
        "beat_marker_refs_enum",
        "chapter_id_uniqueness",
        "pair_id_format",
        "foreshadow_payoff_order",
    )
    overall_passed = all(rule_checks[name].passed for name in non_autofix_rule_names)

    return ValidateResult(
        rule_checks=rule_checks,
        overall_passed=overall_passed,
        needs_review=not overall_passed,
        warnings=warnings,
        auto_corrections=auto_corrections,
    )


def _check_field_completeness(*, chapters: list[JsonDict]) -> bool:
    for chapter in chapters:
        for field in _REQUIRED_CHAPTER_FIELDS:
            value = chapter.get(field)
            if value is None:
                return False
            if isinstance(value, str) and not value.strip():
                return False
            if isinstance(value, list) and len(cast(list[object], value)) == 0:
                return False
    return True


def _check_segment_goal_length(*, chapters: list[JsonDict]) -> bool:
    for chapter in chapters:
        segment_goal = _as_str(chapter.get("segment_goal"), default="").strip()
        if len(segment_goal) < 15:
            return False
    return True


def _check_section_enum(*, chapters: list[JsonDict], valid_sections: frozenset[str]) -> bool:
    for chapter in chapters:
        section = _as_str(chapter.get("section"), default="")
        if section not in valid_sections:
            return False
    return True


def _check_emotion_arc_enum(*, chapters: list[JsonDict]) -> bool:
    for chapter in chapters:
        emotion_arc = _as_str(chapter.get("emotion_arc"), default="")
        if emotion_arc not in _VALID_EMOTION_ARCS:
            return False
    return True


def _check_chapter_tags_nonempty(*, chapters: list[JsonDict]) -> bool:
    for chapter in chapters:
        chapter_tags = _as_str_list(chapter.get("chapter_tags"))
        if len(chapter_tags) == 0:
            return False
    return True


def _check_beat_marker_refs_enum(*, chapters: list[JsonDict]) -> bool:
    for chapter in chapters:
        refs = _as_str_list(chapter.get("beat_marker_refs"))
        for ref in refs:
            if ref not in _VALID_BEAT_MARKER_REFS:
                return False
    return True


def _check_chapter_id_uniqueness(*, chapters: list[JsonDict]) -> bool:
    seen: set[str] = set()
    for chapter in chapters:
        chapter_id = _as_str(chapter.get("chapter_id"), default="").strip()
        if chapter_id in seen:
            return False
        seen.add(chapter_id)
    return True


def _check_pair_id_format(*, chapters: list[JsonDict]) -> bool:
    for chapter in chapters:
        foreshadow_payoff = chapter.get("foreshadow_payoff")
        if foreshadow_payoff is None:
            continue
        if not isinstance(foreshadow_payoff, dict):
            return False
        pair_id = _as_str(cast(JsonDict, foreshadow_payoff).get("pair_id"), default="")
        if not _PAIR_ID_PATTERN.fullmatch(pair_id):
            return False
    return True


def _apply_target_words_consistency(*, chapters: list[JsonDict], words_per_sec: float) -> int:
    auto_corrections = 0
    for chapter in chapters:
        duration = _as_float(chapter.get("target_duration_sec"), default=0.0)
        expected_words = round(duration * words_per_sec)
        current_words = _as_int(chapter.get("target_words"), default=0)
        if current_words != expected_words:
            chapter["target_words"] = expected_words
            auto_corrections += 1
    return auto_corrections


def _check_foreshadow_payoff_order(*, chapters: list[JsonDict]) -> bool:
    payoff_index_by_pair: dict[str, int] = {}
    for index, chapter in enumerate(chapters):
        foreshadow_payoff = chapter.get("foreshadow_payoff")
        if not isinstance(foreshadow_payoff, dict):
            continue
        node = cast(JsonDict, foreshadow_payoff)
        pair_id = _as_str(node.get("pair_id"), default="")
        node_type = _as_str(node.get("type"), default="")
        if node_type == "payoff" and pair_id:
            if pair_id not in payoff_index_by_pair or index < payoff_index_by_pair[pair_id]:
                payoff_index_by_pair[pair_id] = index

    for index, chapter in enumerate(chapters):
        foreshadow_payoff = chapter.get("foreshadow_payoff")
        if not isinstance(foreshadow_payoff, dict):
            continue
        node = cast(JsonDict, foreshadow_payoff)
        pair_id = _as_str(node.get("pair_id"), default="")
        node_type = _as_str(node.get("type"), default="")
        if node_type != "foreshadow":
            continue
        payoff_index = payoff_index_by_pair.get(pair_id)
        if payoff_index is None:
            continue
        if index >= payoff_index:
            return False
    return True


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default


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


def _as_list(value: object) -> list[JsonDict]:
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
            result.append(item.strip())
    return result
