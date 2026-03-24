from __future__ import annotations

from copy import deepcopy
from typing import Any

PARAMETER_MAP: dict[str, dict[str, Any]] = {
    "dialogue_dense": {
        "compression_ratio": {"min": 0.25, "max": 0.35},
        "voiceover_coverage": {"min": 0.60, "max": 0.80},
        "max_subtitle_cps": 22,
        "cuts_per_min": {"min": 8, "max": 15},
    },
    "dialogue_sparse": {
        "compression_ratio": {"min": 0.30, "max": 0.50},
        "voiceover_coverage": {"min": 0.40, "max": 0.60},
        "max_subtitle_cps": 22,
        "cuts_per_min": {"min": 5, "max": 10},
    },
    "visual_only": {
        "compression_ratio": {"min": 0.40, "max": 0.60},
        "voiceover_coverage": {"min": 0.20, "max": 0.40},
        "max_subtitle_cps": 17,
        "cuts_per_min": {"min": 3, "max": 6},
    },
}

GATE_OVERRIDES: dict[str, dict[str, dict[str, dict[str, Any]]]] = {
    "dialogue_dense": {
        "G-Script": {
            "narrative_validation": {"severity": "error"},
            "narrative_review": {"severity": "error"},
            "beat_foreshadow": {"severity": "error"},
            "beat_review": {"severity": "error"},
            "words_deviation": {"expect": [-15.0, 15.0]},
            "total_text_units": {"expect": [400, 3000]},
        },
        "G-ShotPlan": {
            "avg_confidence": {"expect": 0.30},
            "fallback_ratio": {"expect": 25.0},
        },
        "G-EditRhythm": {
            "max_continuous_gap": {"expect": 60.0},
            "transition_bridge_gap": {"expect": 90.0, "severity": "warn"},
            "source_jump_p95": {"expect": 75.0},
            "transition_override_pct": {"expect": 20.0},
        },
        "G-Subtitle": {
            "reading_speed": {"expect": 22.0},
        },
        "G-TTS": {
            "avg_wpm": {"expect": [130, 180]},
        },
    },
    "dialogue_sparse": {
        "G-Script": {
            "narrative_validation": {"severity": "error"},
            "narrative_review": {"severity": "error"},
            "beat_foreshadow": {"severity": "warn"},
            "beat_review": {"severity": "error"},
            "words_deviation": {"expect": [-15.0, 15.0]},
            "total_text_units": {"expect": [500, 2200]},
        },
        "G-ShotPlan": {
            "avg_confidence": {"expect": 0.18},
            "fallback_ratio": {"expect": 35.0},
        },
        "G-EditRhythm": {
            "max_continuous_gap": {"expect": 120.0},
            "transition_bridge_gap": {"expect": 90.0, "severity": "warn"},
            "source_jump_p95": {"expect": 75.0},
            "transition_override_pct": {"expect": 20.0},
        },
        "G-Subtitle": {
            "reading_speed": {"expect": 22.0},
        },
        "G-TTS": {
            "avg_wpm": {"expect": [120, 170]},
        },
    },
    "visual_only": {
        "G-Script": {
            "narrative_validation": {"severity": "error"},
            "narrative_review": {"severity": "error"},
            "beat_foreshadow": {"severity": "warn"},
            "beat_review": {"severity": "error"},
            "words_deviation": {"expect": [-25.0, 25.0]},
            "total_text_units": {"expect": [200, 2000]},
        },
        "G-ShotPlan": {
            "avg_confidence": {"expect": 0.10},
            "fallback_ratio": {"expect": 60.0},
        },
        "G-EditRhythm": {
            "max_continuous_gap": {"expect": 180.0},
            "transition_bridge_gap": {"expect": 90.0, "severity": "warn"},
            "source_jump_p95": {"expect": 75.0},
            "transition_override_pct": {"expect": 20.0},
        },
        "G-Subtitle": {
            "reading_speed": {"expect": 17.0},
        },
        "G-TTS": {
            "avg_wpm": {"expect": [100, 160]},
        },
    },
}


def get_parameters(content_type: str) -> dict[str, Any]:
    if content_type not in PARAMETER_MAP:
        raise ValueError(f"Unknown content type: {content_type}")
    return PARAMETER_MAP[content_type]


def get_gate_overrides(
    content_type: str,
    analysis_result: dict[str, Any] | None = None,
    dialogue_density: float | None = None,
    visual_pace_category: str | None = None,
) -> dict[str, dict[str, dict[str, Any]]]:
    if content_type not in GATE_OVERRIDES:
        raise ValueError(f"Unknown content type: {content_type}")
    overrides = deepcopy(GATE_OVERRIDES[content_type])

    metrics = analysis_result.get("metrics", {}) if isinstance(analysis_result, dict) else {}
    accepted_sparse_asr = bool(metrics.get("accepted_sparse_asr"))
    analysis_overrides = _build_analysis_gate_overrides(
        content_type=content_type,
        accepted_sparse_asr=accepted_sparse_asr,
        dialogue_density=dialogue_density,
        visual_pace_category=visual_pace_category,
    )
    if analysis_overrides:
        overrides["G-Analysis"] = analysis_overrides

    return overrides


def _build_analysis_gate_overrides(
    *,
    content_type: str,
    accepted_sparse_asr: bool,
    dialogue_density: float | None,
    visual_pace_category: str | None,
) -> dict[str, dict[str, Any]]:
    if content_type == "dialogue_dense":
        return {}

    normalized_density = max(0.0, float(dialogue_density or 0.0))
    visual_pace = (visual_pace_category or "").strip().lower()

    coverage_expect = 0.15
    quality_expect = 0.20

    if content_type == "visual_only":
        quality_expect = 0.15
    elif accepted_sparse_asr:
        if visual_pace in {"medium", "high"}:
            quality_expect = 0.15
        else:
            quality_expect = 0.20
    else:
        quality_expect = 0.30 if normalized_density >= 0.25 else 0.20

    return {
        "asr_coverage": {"expect": round(coverage_expect, 3)},
        "asr_quality": {"expect": round(quality_expect, 3)},
    }
