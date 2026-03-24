from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any, cast


def _load_parameter_map() -> Any:
    module_path = Path(__file__).resolve().parents[1] / "lib" / "parameter_map.py"
    spec = importlib.util.spec_from_file_location("content_parameter_map", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load parameter_map module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_pm = _load_parameter_map()
get_gate_overrides = cast(Any, _pm.get_gate_overrides)
PARAMETER_MAP = cast(dict[str, dict[str, Any]], _pm.PARAMETER_MAP)
GATE_OVERRIDES = cast(dict[str, dict[str, dict[str, dict[str, Any]]]], _pm.GATE_OVERRIDES)


def test_dialogue_sparse_sparse_asr_acceptance_relaxes_analysis_warns() -> None:
    overrides = get_gate_overrides(
        "dialogue_sparse",
        analysis_result={"metrics": {"accepted_sparse_asr": True}},
        dialogue_density=0.164,
        visual_pace_category="medium",
    )

    analysis_overrides = overrides["G-Analysis"]
    assert analysis_overrides["asr_coverage"]["expect"] == 0.15
    assert analysis_overrides["asr_quality"]["expect"] == 0.15


def test_dialogue_sparse_without_sparse_asr_acceptance_keeps_analysis_defaults() -> None:
    overrides = get_gate_overrides(
        "dialogue_sparse",
        analysis_result={"metrics": {"accepted_sparse_asr": False}},
        dialogue_density=0.22,
        visual_pace_category="low",
    )

    analysis_overrides = overrides["G-Analysis"]
    assert analysis_overrides["asr_coverage"]["expect"] == 0.15
    assert analysis_overrides["asr_quality"]["expect"] == 0.2


import pytest


# -- CPS / Gate Consistency Tests -- Author: Jimi


@pytest.mark.parametrize("content_type", list(PARAMETER_MAP.keys()))
def test_cps_gate_override_consistency(content_type: str) -> None:
    """PARAMETER_MAP.max_subtitle_cps must equal GATE_OVERRIDES.G-Subtitle.reading_speed."""
    param_cps = PARAMETER_MAP[content_type]["max_subtitle_cps"]
    gate_cps = GATE_OVERRIDES[content_type]["G-Subtitle"]["reading_speed"]["expect"]
    assert param_cps == gate_cps, (
        f"{content_type}: PARAMETER_MAP.max_subtitle_cps={param_cps} "
        f"!= GATE_OVERRIDES.reading_speed={gate_cps}"
    )


@pytest.mark.parametrize("content_type", list(PARAMETER_MAP.keys()))
def test_wpm_cps_physical_consistency(content_type: str) -> None:
    """WPM upper bound converted to CPS must not exceed max_subtitle_cps.

    English avg chars-per-word (with spaces) = 5.54.
    CPS = WPM * 5.54 / 60.
    """
    avg_chars_per_word = 5.54
    wpm_range = GATE_OVERRIDES[content_type]["G-TTS"]["avg_wpm"]["expect"]
    wpm_upper = wpm_range[1]
    derived_cps = wpm_upper * avg_chars_per_word / 60.0
    max_cps = PARAMETER_MAP[content_type]["max_subtitle_cps"]
    assert derived_cps <= max_cps, (
        f"{content_type}: WPM upper {wpm_upper} -> {derived_cps:.1f} CPS "
        f"exceeds max_subtitle_cps={max_cps}"
    )


def test_visual_only_profile_uses_visual_floor_for_analysis_checks() -> None:
    overrides = get_gate_overrides(
        "visual_only",
        analysis_result={"metrics": {"accepted_sparse_asr": False}},
        dialogue_density=0.05,
        visual_pace_category="high",
    )

    analysis_overrides = overrides["G-Analysis"]
    assert analysis_overrides["asr_coverage"]["expect"] == 0.15
    assert analysis_overrides["asr_quality"]["expect"] == 0.15
