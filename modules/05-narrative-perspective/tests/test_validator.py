from __future__ import annotations

# Author: Jimi

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, Protocol, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

templates = import_module("lib.templates")
validator = import_module("lib.validator")


class RuleCheckLike(Protocol):
    passed: bool


class ValidateResultLike(Protocol):
    rule_checks: dict[str, RuleCheckLike]
    overall_passed: bool
    needs_review: bool
    warnings: list[str]


get_template = cast(Callable[[str], object | None], templates.get_template)
validate_constraints = cast(
    Callable[[dict[str, object], object, dict[str, object]], ValidateResultLike],
    validator.validate_constraints,
)


def _make_valid_constraints() -> dict[str, object]:
    return {
        "claim": "Every escape in Fury Road is paid for in blood and sacrifice; freedom is never free.",
        "hook_type": "provocative_question",
        "tension_source": "cumulative_cost",
        "climax_positioning": "final_sacrifice",
        "closing_callback": "cost_tally",
        "person": "third_neutral",
        "catchphrases": ["but freedom has a price", "and the ledger keeps growing"],
        "forbidden_topics": ["behind-the-scenes production"],
        "humor_density_cap": 1,
        "spoiler_strategy": "hint_only",
        "beat_markers": [
            {
                "beat_type": "hook",
                "sequence_id": "seq_001",
                "time_range": None,
                "intent": "Establish the central question: what does freedom cost?",
                "emotion_tag": "tension",
            },
            {
                "beat_type": "escalation",
                "sequence_id": "seq_002",
                "time_range": None,
                "intent": "First major sacrifice and the group loses their lead.",
                "emotion_tag": "tension",
            },
            {
                "beat_type": "climax",
                "sequence_id": "seq_003",
                "time_range": None,
                "intent": "Final chase where every character pays their price.",
                "emotion_tag": "climax",
            },
        ],
    }


def _template() -> object:
    template = get_template("cost_ledger")
    assert template is not None
    return template


def test_valid_constraints_pass() -> None:
    constraints = _make_valid_constraints()
    result = validate_constraints(constraints, _template(), {})

    assert result.overall_passed is True
    assert result.needs_review is False
    assert all(check.passed for check in result.rule_checks.values())
    assert result.warnings == []


def test_missing_field_fails() -> None:
    constraints = _make_valid_constraints()
    _ = constraints.pop("claim")

    result = validate_constraints(constraints, _template(), {})

    assert result.rule_checks["field_completeness"].passed is False
    assert result.overall_passed is False


def test_short_claim_fails() -> None:
    constraints = _make_valid_constraints()
    constraints["claim"] = "too short"

    result = validate_constraints(constraints, _template(), {})

    assert result.rule_checks["claim_length"].passed is False
    assert result.overall_passed is False


def test_invalid_enum_fails() -> None:
    constraints = _make_valid_constraints()
    constraints["hook_type"] = "invalid_hook"

    result = validate_constraints(constraints, _template(), {})

    assert result.rule_checks["enum_legality"].passed is False
    assert result.overall_passed is False


def test_template_mismatch_fails() -> None:
    constraints = _make_valid_constraints()
    constraints["hook_type"] = "in_medias_res"

    result = validate_constraints(constraints, _template(), {})

    assert result.rule_checks["enum_legality"].passed is True
    assert result.rule_checks["template_field_consistency"].passed is False
    assert result.overall_passed is False


def test_humor_density_clipping() -> None:
    constraints = _make_valid_constraints()
    constraints["humor_density_cap"] = 9

    result = validate_constraints(constraints, _template(), {})

    assert constraints["humor_density_cap"] == 5
    assert any("humor_density_cap clipped from 9 to 5" in item for item in result.warnings)


def test_catchphrases_clipping() -> None:
    constraints = _make_valid_constraints()
    constraints["catchphrases"] = ["a", "b", "c", "d"]

    result = validate_constraints(constraints, _template(), {})

    assert constraints["catchphrases"] == ["a", "b", "c"]
    assert any("catchphrases clipped from 4 to 3" in item for item in result.warnings)


def test_forbidden_cross_check() -> None:
    constraints = _make_valid_constraints()
    constraints["forbidden_topics"] = ["freedom cost"]
    markers = cast(list[dict[str, object]], constraints["beat_markers"])
    markers[0]["intent"] = "The freedom cost keeps rising with each failed choice."

    result = validate_constraints(constraints, _template(), {})

    assert result.rule_checks["forbidden_cross_check"].passed is False
    assert result.overall_passed is False
