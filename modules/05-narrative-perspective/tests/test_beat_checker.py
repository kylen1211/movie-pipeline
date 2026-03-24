from __future__ import annotations

# Author: Jimi

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, Protocol, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

beat_checker = import_module("lib.beat_checker")


class BeatCheckResultLike(Protocol):
    valid_markers: list[dict[str, object]]
    invalid_markers: list[dict[str, object]]
    all_valid: bool


check_beat_markers = cast(
    Callable[[list[dict[str, object]], frozenset[str], float], BeatCheckResultLike],
    beat_checker.check_beat_markers,
)
generate_fallback_markers = cast(
    Callable[[list[dict[str, object]]], list[dict[str, object]]],
    beat_checker.generate_fallback_markers,
)


def _valid_markers() -> list[dict[str, object]]:
    return [
        {
            "beat_type": "hook",
            "sequence_id": "seq_001",
            "time_range": None,
            "intent": "Open with a clear central conflict and urgency.",
            "emotion_tag": "tension",
        },
        {
            "beat_type": "climax",
            "sequence_id": "seq_003",
            "time_range": None,
            "intent": "Resolve the highest stakes with a costly decision.",
            "emotion_tag": "climax",
        },
        {
            "beat_type": "close",
            "sequence_id": "seq_004",
            "time_range": None,
            "intent": "Land a final reflection and emotional cooldown.",
            "emotion_tag": "calm",
        },
    ]


def test_valid_markers_pass() -> None:
    markers = _valid_markers()
    result = check_beat_markers(markers, frozenset({"seq_001", "seq_003", "seq_004"}), 300.0)

    assert result.all_valid is True
    assert result.invalid_markers == []
    assert result.valid_markers == markers


def test_invalid_beat_type_fails() -> None:
    bad_marker: dict[str, object] = {
        "beat_type": "invalid",
        "sequence_id": "seq_001",
        "time_range": None,
        "intent": "This intent is long enough to satisfy minimum length.",
        "emotion_tag": "tension",
    }
    result = check_beat_markers([bad_marker], frozenset({"seq_001"}), 120.0)

    assert result.all_valid is False
    assert bad_marker in result.invalid_markers


def test_short_intent_fails() -> None:
    bad_marker: dict[str, object] = {
        "beat_type": "hook",
        "sequence_id": "seq_001",
        "time_range": None,
        "intent": "too short",
        "emotion_tag": "tension",
    }
    result = check_beat_markers([bad_marker], frozenset({"seq_001"}), 120.0)

    assert result.all_valid is False
    assert bad_marker in result.invalid_markers


def test_fallback_markers() -> None:
    sequences: list[dict[str, object]] = [
        {"id": "seq_001"},
        {"id": "seq_002"},
        {"id": "seq_003"},
        {"id": "seq_004"},
    ]
    markers = generate_fallback_markers(sequences)

    assert len(markers) == 3
    assert [m["beat_type"] for m in markers] == ["hook", "climax", "close"]


def test_fallback_empty_sequences() -> None:
    assert generate_fallback_markers([]) == []


def test_sequence_id_validation() -> None:
    valid_marker: dict[str, object] = {
        "beat_type": "hook",
        "sequence_id": "seq_001",
        "time_range": None,
        "intent": "Introduce the setup with enough detail for validity.",
        "emotion_tag": "tension",
    }
    unknown_marker: dict[str, object] = {
        "beat_type": "climax",
        "sequence_id": "seq_999",
        "time_range": None,
        "intent": "Deliver a payoff that still has a clear dramatic purpose.",
        "emotion_tag": "climax",
    }
    result = check_beat_markers([valid_marker, unknown_marker], frozenset({"seq_001"}), 180.0)

    assert valid_marker in result.valid_markers
    assert unknown_marker in result.invalid_markers
    assert result.all_valid is False
