from __future__ import annotations

# Author: Jimi

import importlib
import logging
import sys
import unittest
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

JsonDict = dict[str, object]

_rhythm = importlib.import_module("lib.rhythm")

apply_rhythm_adjustments = cast(
    Callable[..., tuple[list[str], bool]], getattr(_rhythm, "apply_rhythm_adjustments")
)
build_segment_profile = cast(
    Callable[..., dict[str, float]], getattr(_rhythm, "_build_segment_profile")
)

_logger = logging.getLogger("test_rhythm")


def _vclip(
    anchor: str, chapter_id: str, tl_start: float, tl_end: float, in_pt: float = 0.0
) -> JsonDict:
    return {
        "track_id": "video",
        "clip_ref": "proxy.mp4",
        "in_point": in_pt,
        "out_point": round(in_pt + (tl_end - tl_start), 3),
        "timeline_start": tl_start,
        "timeline_end": tl_end,
        "transition": {"type": "cut", "duration": 0.0},
        "narration_anchor": anchor,
        "chapter_id": chapter_id,
        "volume_db": -100.0,
    }


def _segment(
    anchor: str,
    *,
    section: str = "development",
    visual_intent: str = "",
    shot_hint_keywords: list[str] | None = None,
) -> JsonDict:
    return {
        "id": anchor,
        "section": section,
        "visual_intent": visual_intent,
        "shot_hint_keywords": shot_hint_keywords or [],
    }


def _nclip(anchor: str, tl_start: float, tl_end: float) -> JsonDict:
    return {
        "track_id": "narration",
        "clip_ref": "vo.wav",
        "in_point": tl_start,
        "out_point": tl_end,
        "timeline_start": tl_start,
        "timeline_end": tl_end,
        "transition": {"type": "cut", "duration": 0.0},
        "narration_anchor": anchor,
        "chapter_id": "ch_001",
        "volume_db": 0.0,
    }


class TestApplyRhythmAdjustments(unittest.TestCase):
    def test_tension_shortens_clips(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 5.0), _vclip("s1", "ch_001", 5.0, 10.0)]
        narration = [_nclip("s1", 0.0, 8.5)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001", "emotion_arc": "tension"}]
        warnings, nr = apply_rhythm_adjustments(
            video_clips=video,
            chapters=chapters,
            narration_clips=narration,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            proxy_duration_sec=120.0,
            segments=[_segment("s1")],
            logger=_logger,
        )
        dur0 = cast(float, video[0]["timeline_end"]) - cast(float, video[0]["timeline_start"])
        self.assertLessEqual(dur0, 5.0)

    def test_awe_lengthens_clips(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 4.0)]
        narration = [_nclip("s1", 0.0, 5.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001", "emotion_arc": "awe"}]
        warnings, nr = apply_rhythm_adjustments(
            video_clips=video,
            chapters=chapters,
            narration_clips=narration,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            proxy_duration_sec=120.0,
            segments=[_segment("s1")],
            logger=_logger,
        )
        dur = cast(float, video[0]["timeline_end"]) - cast(float, video[0]["timeline_start"])
        self.assertGreaterEqual(dur, 4.0)

    def test_neutral_no_change(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 5.0)]
        narration = [_nclip("s1", 0.0, 5.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001", "emotion_arc": "neutral"}]
        warnings, nr = apply_rhythm_adjustments(
            video_clips=video,
            chapters=chapters,
            narration_clips=narration,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            proxy_duration_sec=120.0,
            segments=[_segment("s1")],
            logger=_logger,
        )
        dur = cast(float, video[0]["timeline_end"]) - cast(float, video[0]["timeline_start"])
        self.assertAlmostEqual(dur, 5.0, places=1)

    def test_clamp_to_min_max(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 0.5)]
        narration = [_nclip("s1", 0.0, 1.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001", "emotion_arc": "climax"}]
        warnings, nr = apply_rhythm_adjustments(
            video_clips=video,
            chapters=chapters,
            narration_clips=narration,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            proxy_duration_sec=120.0,
            segments=[_segment("s1")],
            logger=_logger,
        )
        dur = cast(float, video[0]["timeline_end"]) - cast(float, video[0]["timeline_start"])
        self.assertGreaterEqual(dur, 0.8)

    def test_large_delta_raises_value_error(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 1.0)]
        narration = [_nclip("s1", 0.0, 100.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001", "emotion_arc": "neutral"}]
        with self.assertRaises(ValueError):
            apply_rhythm_adjustments(
                video_clips=video,
                chapters=chapters,
                narration_clips=narration,
                min_shot_duration_sec=1.0,
                max_shot_duration_sec=8.0,
                proxy_duration_sec=120.0,
                segments=[_segment("s1")],
                logger=_logger,
            )

    def test_out_point_clamped_to_proxy(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 5.0, in_pt=115.0)]
        narration = [_nclip("s1", 0.0, 5.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001", "emotion_arc": "neutral"}]
        apply_rhythm_adjustments(
            video_clips=video,
            chapters=chapters,
            narration_clips=narration,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            proxy_duration_sec=120.0,
            segments=[_segment("s1")],
            logger=_logger,
        )
        self.assertLessEqual(cast(float, video[0]["out_point"]), 120.0)

    def test_climax_action_segment_uses_faster_profile(self) -> None:
        profile = build_segment_profile(
            _segment(
                "s1",
                section="climax",
                visual_intent="A larger dragon crashes into the frame and tears into the fight.",
                shot_hint_keywords=["action", "tracking"],
            )
        )
        self.assertLess(profile["pace_factor"], 1.0)
        self.assertLess(profile["max_shot_sec"], 8.0)

    def test_resolution_segment_uses_slower_profile(self) -> None:
        profile = build_segment_profile(
            _segment(
                "s1",
                section="resolution",
                visual_intent="The camera lingers on a lonely walk away across the landscape.",
                shot_hint_keywords=["wide-shot"],
            )
        )
        self.assertGreater(profile["pace_factor"], 1.0)
        self.assertGreater(profile["min_shot_sec"], 1.0)


if __name__ == "__main__":
    unittest.main()
