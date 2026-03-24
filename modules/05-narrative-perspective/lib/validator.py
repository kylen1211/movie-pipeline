from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

from .templates import (
    VALID_BEAT_TYPES,
    VALID_CLOSING_CALLBACKS,
    VALID_CLIMAX_POSITIONINGS,
    VALID_EMOTION_TAGS,
    VALID_HOOK_TYPES,
    VALID_PERSONS,
    VALID_SPOILER_STRATEGIES,
    VALID_TENSION_SOURCES,
    NarrativeTemplate,
)

JsonDict = dict[str, object]

# Author: Jimi

_REQUIRED_FIELDS = (
    "claim",
    "hook_type",
    "tension_source",
    "climax_positioning",
    "closing_callback",
    "person",
    "catchphrases",
    "forbidden_topics",
    "humor_density_cap",
    "spoiler_strategy",
    "beat_markers",
)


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


def validate_constraints(
    data: JsonDict,
    template: NarrativeTemplate,
    params: JsonDict,
) -> ValidateResult:
    warnings: list[str] = []
    constraints = data
    constraints["humor_density_cap"] = _clip_humor_density_cap(
        constraints.get("humor_density_cap"),
        warnings=warnings,
    )
    constraints["catchphrases"] = _clip_catchphrases(
        constraints.get("catchphrases"), warnings=warnings
    )
    constraints["forbidden_topics"] = _clip_forbidden_topics(
        constraints.get("forbidden_topics"),
        warnings=warnings,
    )

    claim = _as_str(constraints.get("claim"), default="")
    hook_type = _as_str(constraints.get("hook_type"), default="")
    tension_source = _as_str(constraints.get("tension_source"), default="")
    climax_positioning = _as_str(constraints.get("climax_positioning"), default="")
    closing_callback = _as_str(constraints.get("closing_callback"), default="")
    person = _as_str(constraints.get("person"), default="")
    spoiler_strategy = _as_str(constraints.get("spoiler_strategy"), default="")
    catchphrases = _as_str_list(constraints.get("catchphrases"))
    forbidden_topics = _as_str_list(constraints.get("forbidden_topics"))
    beat_markers = _as_marker_list(constraints.get("beat_markers"))

    rule_checks: dict[str, RuleCheck] = {}

    field_ok = _check_field_completeness(constraints)
    rule_checks["field_completeness"] = RuleCheck(
        passed=field_ok,
        reason=None if field_ok else "required fields must be present and non-empty",
    )

    claim_ok = len(claim.strip()) >= 20
    rule_checks["claim_length"] = RuleCheck(
        passed=claim_ok,
        reason=None if claim_ok else "claim must be at least 20 characters",
    )

    enum_ok = _check_enum_legality(
        hook_type=hook_type,
        tension_source=tension_source,
        climax_positioning=climax_positioning,
        closing_callback=closing_callback,
        person=person,
        spoiler_strategy=spoiler_strategy,
        beat_markers=beat_markers,
    )
    rule_checks["enum_legality"] = RuleCheck(
        passed=enum_ok,
        reason=None if enum_ok else "contains enum values outside allowed sets",
    )

    template_ok = (
        hook_type in template.allowed_hook_type
        and tension_source in template.allowed_tension_source
        and climax_positioning in template.allowed_climax_positioning
        and closing_callback in template.allowed_closing_callback
    )
    rule_checks["template_field_consistency"] = RuleCheck(
        passed=template_ok,
        reason=None if template_ok else "enum values are not allowed by selected template",
    )

    rule_checks["value_ranges"] = RuleCheck(passed=True)

    beat_count = len(beat_markers)
    beat_count_ok = 3 <= beat_count <= 7
    rule_checks["beat_markers_count"] = RuleCheck(
        passed=beat_count_ok,
        reason=None if beat_count_ok else "beat_markers count must be in [3, 7]",
    )

    has_hook = any(
        _as_str(marker.get("beat_type"), default="") == "hook" for marker in beat_markers
    )
    has_climax = any(
        _as_str(marker.get("beat_type"), default="") == "climax" for marker in beat_markers
    )
    required_types_ok = has_hook and has_climax
    rule_checks["beat_markers_required_types"] = RuleCheck(
        passed=required_types_ok,
        reason=None if required_types_ok else "beat_markers must include at least hook and climax",
    )

    intents_ok = True
    for marker in beat_markers:
        if len(_as_str(marker.get("intent"), default="").strip()) < 10:
            intents_ok = False
            break
    rule_checks["beat_markers_intent"] = RuleCheck(
        passed=intents_ok,
        reason=None if intents_ok else "each beat_marker.intent must be at least 10 characters",
    )

    rule_checks["catchphrases_count"] = RuleCheck(passed=True)
    rule_checks["catchphrases_length"] = RuleCheck(passed=True)

    pronoun_ok = _check_person_pronoun_consistency(person=person, catchphrases=catchphrases)
    rule_checks["person_pronoun_consistency"] = RuleCheck(
        passed=pronoun_ok,
        reason=None if pronoun_ok else "person is inconsistent with pronoun usage in catchphrases",
    )

    forbidden_ok = _check_forbidden_cross(
        forbidden_topics=forbidden_topics, beat_markers=beat_markers
    )
    rule_checks["forbidden_cross_check"] = RuleCheck(
        passed=forbidden_ok,
        reason=None if forbidden_ok else "forbidden_topics appears in beat_markers intent",
    )

    rule_checks["forbidden_topics_count"] = RuleCheck(passed=True)

    _ = params

    non_clip_rule_names = (
        "field_completeness",
        "claim_length",
        "enum_legality",
        "template_field_consistency",
        "beat_markers_count",
        "beat_markers_required_types",
        "beat_markers_intent",
        "person_pronoun_consistency",
        "forbidden_cross_check",
    )
    overall_passed = all(rule_checks[name].passed for name in non_clip_rule_names)

    return ValidateResult(
        rule_checks=rule_checks,
        overall_passed=overall_passed,
        needs_review=not overall_passed,
        warnings=warnings,
    )


def _check_field_completeness(data: JsonDict) -> bool:
    for field in _REQUIRED_FIELDS:
        value = data.get(field)
        if value is None:
            return False
        if isinstance(value, str) and not value.strip():
            return False
        if isinstance(value, list) and len(cast(list[object], value)) == 0:
            return False
    beat_markers = _as_marker_list(data.get("beat_markers"))
    for marker in beat_markers:
        beat_type = _as_str(marker.get("beat_type"), default="").strip()
        intent = _as_str(marker.get("intent"), default="").strip()
        emotion_tag = _as_str(marker.get("emotion_tag"), default="").strip()
        if not beat_type or not intent or not emotion_tag:
            return False
    return True


def _check_enum_legality(
    *,
    hook_type: str,
    tension_source: str,
    climax_positioning: str,
    closing_callback: str,
    person: str,
    spoiler_strategy: str,
    beat_markers: list[JsonDict],
) -> bool:
    top_level_ok = (
        hook_type in VALID_HOOK_TYPES
        and tension_source in VALID_TENSION_SOURCES
        and climax_positioning in VALID_CLIMAX_POSITIONINGS
        and closing_callback in VALID_CLOSING_CALLBACKS
        and person in VALID_PERSONS
        and spoiler_strategy in VALID_SPOILER_STRATEGIES
    )
    if not top_level_ok:
        return False
    for marker in beat_markers:
        beat_type = _as_str(marker.get("beat_type"), default="")
        emotion_tag = _as_str(marker.get("emotion_tag"), default="")
        if beat_type not in VALID_BEAT_TYPES or emotion_tag not in VALID_EMOTION_TAGS:
            return False
    return True


def _check_person_pronoun_consistency(*, person: str, catchphrases: list[str]) -> bool:
    lowered = " ".join(catchphrases).lower()
    if person in {"third_neutral", "third_sardonic"}:
        if (
            _contains_word(lowered, "i")
            or _contains_word(lowered, "my")
            or _contains_word(lowered, "me")
        ):
            return False
        return True
    if person == "first_person":
        sentence_start_subject = re.compile(r"(^|[.!?]\s+)(he|she|they)\b", re.IGNORECASE)
        return sentence_start_subject.search(" ".join(catchphrases)) is None
    return True


def _check_forbidden_cross(*, forbidden_topics: list[str], beat_markers: list[JsonDict]) -> bool:
    intents = "\n".join(
        _as_str(marker.get("intent"), default="") for marker in beat_markers
    ).lower()
    for topic in forbidden_topics:
        keyword = topic.strip().lower()
        if not keyword:
            continue
        if keyword in intents:
            return False
    return True


def _clip_humor_density_cap(value: object, *, warnings: list[str]) -> int:
    number = _as_int(value, default=3)
    clipped = max(0, min(5, number))
    if clipped != number:
        warnings.append(f"humor_density_cap clipped from {number} to {clipped}")
    return clipped


def _clip_catchphrases(value: object, *, warnings: list[str]) -> list[str]:
    phrases = _as_str_list(value)
    if len(phrases) > 3:
        warnings.append(f"catchphrases clipped from {len(phrases)} to 3")
        phrases = phrases[:3]

    clipped_phrases: list[str] = []
    for phrase in phrases:
        normalized = phrase.strip()
        if len(normalized) > 50:
            warnings.append("catchphrase clipped to 50 characters")
            clipped_phrases.append(normalized[:50])
            continue
        clipped_phrases.append(normalized)
    return clipped_phrases


def _clip_forbidden_topics(value: object, *, warnings: list[str]) -> list[str]:
    topics = _as_str_list(value)
    if len(topics) > 10:
        warnings.append(f"forbidden_topics clipped from {len(topics)} to 10")
        return topics[:10]
    return topics


def _contains_word(text: str, word: str) -> bool:
    pattern = re.compile(r"\b" + re.escape(word) + r"\b", re.IGNORECASE)
    return pattern.search(text) is not None


def _as_marker_list(value: object) -> list[JsonDict]:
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
