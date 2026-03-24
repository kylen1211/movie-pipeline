from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

JsonDict = dict[str, object]

stage2_worker = import_module("stage2_worker")
sanitize_segments = cast(
    Callable[[list[JsonDict]], list[JsonDict]], stage2_worker._sanitize_segments
)


def test_sanitize_segments_clamps_to_valid_word_spans() -> None:
    segments: list[JsonDict] = [
        {
            "start_sec": 155.28,
            "end_sec": 185.12,
            "text": "I've been alone for as long as I can remember.",
            "confidence": 0.537,
            "words": [
                {"word": "I've", "start": 155.28, "end": 155.28, "confidence": 0.012},
                {"word": "alone", "start": 155.28, "end": 155.58, "confidence": 0.003},
                {"word": "as", "start": 155.58, "end": 185.12, "confidence": 0.003},
            ],
        }
    ]

    cleaned = sanitize_segments(segments)

    assert len(cleaned) == 1
    assert cleaned[0]["start_sec"] == 155.28
    assert cleaned[0]["end_sec"] == 155.58
    assert len(cast(list[object], cleaned[0]["words"])) == 1


def test_sanitize_segments_drops_pathological_long_low_density_segment() -> None:
    segments: list[JsonDict] = [
        {
            "start_sec": 0.0,
            "end_sec": 40.0,
            "text": "Come on.",
            "confidence": 0.4,
            "words": [],
        }
    ]

    cleaned = sanitize_segments(segments)

    assert cleaned == []
