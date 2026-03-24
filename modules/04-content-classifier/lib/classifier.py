from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ContentType = Literal["dialogue_dense", "dialogue_sparse", "visual_only"]
VisualPaceCategory = Literal["high", "medium", "low"]

_DENSE_THRESHOLD = 0.50
_SPARSE_THRESHOLD = 0.10
_PACE_HIGH = 12.0
_PACE_LOW = 4.0


@dataclass(frozen=True, slots=True)
class ClassificationResult:
    content_type: ContentType
    dialogue_density: float
    visual_pace: float
    visual_pace_category: VisualPaceCategory


def classify(
    *,
    asr_coverage_ratio: float,
    shot_count: int,
    duration_sec: float,
) -> ClassificationResult:
    dialogue_density = max(0.0, asr_coverage_ratio)
    visual_pace = shot_count / (duration_sec / 60.0) if duration_sec > 0 else 0.0

    if dialogue_density >= _DENSE_THRESHOLD:
        content_type: ContentType = "dialogue_dense"
    elif dialogue_density >= _SPARSE_THRESHOLD:
        content_type = "dialogue_sparse"
    else:
        content_type = "visual_only"

    if visual_pace >= _PACE_HIGH:
        visual_pace_category: VisualPaceCategory = "high"
    elif visual_pace >= _PACE_LOW:
        visual_pace_category = "medium"
    else:
        visual_pace_category = "low"

    return ClassificationResult(
        content_type=content_type,
        dialogue_density=round(dialogue_density, 4),
        visual_pace=round(visual_pace, 2),
        visual_pace_category=visual_pace_category,
    )
