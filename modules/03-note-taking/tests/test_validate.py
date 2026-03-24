from __future__ import annotations

# Author: Jimi

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, Protocol, cast

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

validate = import_module("lib.validate")


class NoteValidationErrorLike(Protocol):
    code: str
    tier: str


NoteValidationError = cast(type[Exception], validate.NoteValidationError)
build_note_validation_error = cast(Callable[..., Exception], validate.NoteValidationError)
compute_asr_coverage_ratio = cast(
    Callable[[list[dict[str, object]], float], float],
    validate.compute_asr_coverage_ratio,
)
validate_asr_coverage = cast(Callable[[float, bool], str], validate.validate_asr_coverage)
validate_sequence_count = cast(Callable[[int, int], None], validate.validate_sequence_count)
validate_shot_count = cast(Callable[[int, float], None], validate.validate_shot_count)


def test_validate_asr_coverage_returns_degradable_for_25_9_percent_no_subtitle() -> None:
    result = validate_asr_coverage(0.259, False)

    assert result == "degradable"


def test_validate_asr_coverage_returns_pass_for_35_percent() -> None:
    result = validate_asr_coverage(0.35, False)

    assert result == "pass"


def test_validate_asr_coverage_near_zero_without_subtitle_raises_unrecoverable() -> None:
    with pytest.raises(NoteValidationError) as exc_info:
        _ = validate_asr_coverage(0.005, False)

    error = cast(NoteValidationErrorLike, cast(object, exc_info.value))
    assert error.code == "NOTE_ASR_COVERAGE_LOW"
    assert error.tier == "unrecoverable"


def test_validate_asr_coverage_returns_degradable_for_10_percent_with_subtitle() -> None:
    result = validate_asr_coverage(0.10, True)

    assert result == "degradable"


def test_validate_asr_coverage_uses_exact_thresholds() -> None:
    assert validate_asr_coverage(0.30, False) == "pass"
    assert validate_asr_coverage(0.15, False) == "degradable"
    with pytest.raises(NoteValidationError):
        _ = validate_asr_coverage(0.009, False)


def test_validate_asr_coverage_custom_pass_coverage() -> None:
    assert validate.validate_asr_coverage(0.25, False, pass_coverage=0.25) == "pass"
    assert validate.validate_asr_coverage(0.24, False, pass_coverage=0.25) == "degradable"
    assert validate.validate_asr_coverage(0.35, False, pass_coverage=0.4) == "degradable"


def test_validate_asr_coverage_near_zero_still_raises_when_min_coverage_is_zero() -> None:
    with pytest.raises(NoteValidationError):
        _ = validate.validate_asr_coverage(0.005, False, min_coverage=0.0)


def test_compute_asr_coverage_ratio_returns_zero_when_proxy_duration_zero() -> None:
    segments: list[dict[str, object]] = [{"start_sec": 0.0, "end_sec": 12.0}]

    result = compute_asr_coverage_ratio(segments, 0.0)

    assert result == 0.0


def test_compute_asr_coverage_ratio_uses_sanitized_word_spans_union() -> None:
    segments: list[dict[str, object]] = [
        {
            "start_sec": 0.0,
            "end_sec": 10.0,
            "text": "Come on, Skiz!",
            "words": [
                {"start": 0.0, "end": 0.5},
                {"start": 0.5, "end": 8.0},
            ],
        },
        {
            "start_sec": 9.0,
            "end_sec": 12.0,
            "text": "Thank you.",
            "words": [
                {"start": 9.0, "end": 10.0},
                {"start": 10.0, "end": 12.0},
            ],
        },
    ]

    result = compute_asr_coverage_ratio(segments, 20.0)

    assert result == pytest.approx(0.175)


def test_validate_shot_count_valid_range_does_not_raise() -> None:
    validate_shot_count(300, 600.0)


def test_validate_shot_count_out_of_range_raises_unrecoverable() -> None:
    with pytest.raises(NoteValidationError) as exc_info:
        validate_shot_count(1, 600.0)

    error = cast(NoteValidationErrorLike, cast(object, exc_info.value))
    assert error.tier == "unrecoverable"


def test_validate_sequence_count_greater_than_shot_count_raises() -> None:
    with pytest.raises(NoteValidationError):
        validate_sequence_count(11, 10)


def test_note_validation_error_invalid_tier_raises_value_error() -> None:
    with pytest.raises(ValueError):
        _ = build_note_validation_error(
            code="NOTE_INVALID_TIER",
            tier="invalid",
            message="invalid tier",
        )
