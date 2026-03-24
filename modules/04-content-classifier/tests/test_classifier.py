from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any, cast


def _load_classifier() -> Any:
    module_path = Path(__file__).resolve().parents[1] / "lib" / "classifier.py"
    spec = importlib.util.spec_from_file_location("content_classifier", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load classifier module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


classify = cast(Any, _load_classifier().classify)


def test_classify_dialogue_dense() -> None:
    result = classify(asr_coverage_ratio=0.62, shot_count=80, duration_sec=600.0)
    assert result.content_type == "dialogue_dense"
    assert result.visual_pace_category == "medium"


def test_classify_dialogue_sparse() -> None:
    result = classify(asr_coverage_ratio=0.39, shot_count=167, duration_sec=888.0)
    assert result.content_type == "dialogue_sparse"
    assert result.visual_pace == 11.28
    assert result.visual_pace_category == "medium"


def test_classify_visual_only_when_low_dialogue() -> None:
    result = classify(asr_coverage_ratio=0.05, shot_count=20, duration_sec=600.0)
    assert result.content_type == "visual_only"
    assert result.visual_pace_category == "low"


def test_classify_zero_duration_is_safe() -> None:
    result = classify(asr_coverage_ratio=0.2, shot_count=10, duration_sec=0.0)
    assert result.content_type == "dialogue_sparse"
    assert result.visual_pace == 0.0
    assert result.visual_pace_category == "low"
