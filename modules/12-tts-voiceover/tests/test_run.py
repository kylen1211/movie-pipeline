from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

run = import_module("run")

prepare_tts_text = cast(
    Callable[..., tuple[str, list[dict[str, object]]]], getattr(run, "_prepare_tts_text")
)
build_needs_review_reasons = cast(
    Callable[..., list[str]], getattr(run, "_build_needs_review_reasons")
)
detect_source_text_anomalies = cast(
    Callable[..., list[str]], getattr(run, "_detect_source_text_anomalies")
)


def test_prepare_tts_text_applies_pronunciation_aliases() -> None:
    spoken_text, aliases = prepare_tts_text(
        text="Sintel protects Scales in the dragonlands.",
        pronunciation_notes={
            "Sintel": "SIN-tel",
            "Scales": "SKAYLZ",
            "dragonlands": "dragon lands",
        },
    )

    assert spoken_text == "SIN-tel protects SKAYLZ in the dragon lands."
    assert len(aliases) == 3


def test_build_needs_review_reasons_marks_missing_boundaries_and_text_anomaly() -> None:
    reasons = build_needs_review_reasons(
        segment_status="ok",
        wpm_in_range=True,
        has_word_boundaries=False,
        is_dummy=False,
        has_source_text_anomalies=True,
    )

    assert "no_word_boundaries" in reasons
    assert "source_text_anomaly" in reasons


def test_detect_source_text_anomalies_ignores_normal_once_plus_hard_word_phrase() -> None:
    anomalies = detect_source_text_anomalies(
        text="Once Scales gains strength, Sintel starts to smile again.",
        hard_words=["Scales", "Sintel"],
    )

    assert anomalies == []
