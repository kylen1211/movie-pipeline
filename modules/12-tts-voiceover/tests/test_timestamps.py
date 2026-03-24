from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

timestamps = import_module("lib.timestamps")
aggregate_word_boundaries = cast(
    Callable[..., list[dict[str, object]]], getattr(timestamps, "aggregate_word_boundaries")
)


def test_aggregate_word_boundaries_matches_alias_spoken_text() -> None:
    sentences = aggregate_word_boundaries(
        "Sintel protects Scales.",
        [
            {"text": "SIN-tel", "offset_ms": 0.0, "duration_ms": 300.0},
            {"text": "protects", "offset_ms": 300.0, "duration_ms": 250.0},
            {"text": "SKAYLZ", "offset_ms": 550.0, "duration_ms": 350.0},
        ],
        1.0,
        spoken_text="SIN-tel protects SKAYLZ.",
    )

    assert len(sentences) == 1
    assert sentences[0]["text"] == "Sintel protects Scales."
    assert sentences[0]["offset_sec"] == 0.0
    assert sentences[0]["duration_sec"] == 0.9
