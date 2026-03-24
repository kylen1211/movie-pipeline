from __future__ import annotations

# Author: Jimi

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

text_control = import_module("lib.text_control")
derive_text_control_profile = cast(
    Callable[[dict[str, object]], dict[str, object]],
    text_control.derive_text_control_profile,
)


def test_derive_basic() -> None:
    profile = derive_text_control_profile(
        {
            "template_id": "cost_ledger",
            "hook_type": "provocative_question",
            "tension_source": "cumulative_cost",
            "person": "third_neutral",
            "humor_density_cap": 1,
        }
    )

    assert profile["schema_version"] == "1.0"
    assert profile["source_template_id"] == "cost_ledger"
    assert profile["tempo"] == "medium_steady"
    assert profile["punchline_frequency"] == "low"
    assert profile["sentence_length_preference"] == "mixed"
    assert profile["cliffhanger_punctuation"] == "ellipsis_heavy"
    assert profile["connector_set"] == [
        "but",
        "and yet",
        "the cost was",
        "what they lost was",
    ]


def test_tempo_mapping() -> None:
    fast = derive_text_control_profile({"tension_source": "time_pressure"})
    slow = derive_text_control_profile({"tension_source": "mystery_rules"})

    assert fast["tempo"] == "fast_short"
    assert slow["tempo"] == "slow_deliberate"


def test_punchline_frequency() -> None:
    assert derive_text_control_profile({"humor_density_cap": 0})["punchline_frequency"] == "none"
    assert derive_text_control_profile({"humor_density_cap": 1})["punchline_frequency"] == "low"
    assert derive_text_control_profile({"humor_density_cap": 3})["punchline_frequency"] == "medium"
    assert derive_text_control_profile({"humor_density_cap": 5})["punchline_frequency"] == "high"


def test_sentence_length_by_person() -> None:
    first = derive_text_control_profile({"person": "first_person"})
    neutral = derive_text_control_profile({"person": "third_neutral"})

    assert first["sentence_length_preference"] == "short_dominant"
    assert neutral["sentence_length_preference"] == "mixed"


def test_countdown_override() -> None:
    profile = derive_text_control_profile(
        {
            "hook_type": "countdown_start",
            "tension_source": "moral_dilemma",
        }
    )

    assert profile["tempo"] == "fast_short"
