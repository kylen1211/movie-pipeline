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

_layout = importlib.import_module("lib.layout")

build_narration_track = cast(
    Callable[..., list[JsonDict]], getattr(_layout, "build_narration_track")
)
build_video_track = cast(Callable[..., list[JsonDict]], getattr(_layout, "build_video_track"))
enforce_monotonic_source = cast(Callable[..., int], getattr(_layout, "enforce_monotonic_source"))
clamp_source_to_narrative_end = cast(
    Callable[..., int], getattr(_layout, "clamp_source_to_narrative_end")
)

_logger = logging.getLogger("test_layout")


def _seg(sid: str, offset: float, duration: float, chapter_id: str = "ch_001") -> JsonDict:
    return {"id": sid, "offset_sec": offset, "duration_sec": duration, "chapter_id": chapter_id}


class TestBuildNarrationTrack(unittest.TestCase):
    def test_basic_narration_clips(self) -> None:
        segs = [_seg("s1", 0.0, 5.0), _seg("s2", 5.0, 7.0)]
        clips = build_narration_track(segments=segs, narration_clip_ref="vo.wav", logger=_logger)
        self.assertEqual(len(clips), 2)
        self.assertEqual(clips[0]["track_id"], "narration")
        self.assertEqual(clips[0]["clip_ref"], "vo.wav")
        self.assertAlmostEqual(cast(float, clips[0]["in_point"]), 0.0)
        self.assertAlmostEqual(cast(float, clips[0]["out_point"]), 5.0)
        self.assertAlmostEqual(cast(float, clips[0]["timeline_start"]), 0.0)
        self.assertAlmostEqual(cast(float, clips[0]["volume_db"]), 0.0)
        self.assertEqual(clips[0]["narration_anchor"], "s1")

    def test_zero_duration_skipped(self) -> None:
        segs = [_seg("s1", 0.0, 0.0), _seg("s2", 0.0, 5.0)]
        clips = build_narration_track(segments=segs, narration_clip_ref="vo.wav", logger=_logger)
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0]["narration_anchor"], "s2")

    def test_all_required_fields_present(self) -> None:
        segs = [_seg("s1", 0.0, 5.0)]
        clips = build_narration_track(segments=segs, narration_clip_ref="vo.wav", logger=_logger)
        required = {
            "track_id",
            "clip_ref",
            "in_point",
            "out_point",
            "timeline_start",
            "timeline_end",
            "transition",
            "narration_anchor",
            "chapter_id",
            "volume_db",
        }
        self.assertEqual(set(clips[0].keys()), required)

    def test_segment_shots_map_is_used_before_chapter_redistribution(self) -> None:
        chapter: JsonDict = {
            "chapter_id": "ch_001",
            "chapter_label": "Ch1",
            "emotion_arc": "tension",
            "segment_ids": ["s1", "s2"],
            "segments": [
                {"id": "s1", "offset_sec": 0.0, "duration_sec": 4.0},
                {"id": "s2", "offset_sec": 4.0, "duration_sec": 4.0},
            ],
            "shots": [
                {"shot_id": "sh1", "in_point": 0.0, "out_point": 2.0, "source": "scene_index"},
                {"shot_id": "sh2", "in_point": 2.0, "out_point": 4.0, "source": "scene_index"},
            ],
            "segment_shots_map": {
                "s2": [
                    {
                        "shot_id": "sh9",
                        "in_point": 30.0,
                        "out_point": 34.0,
                        "source": "shot_plan",
                    }
                ]
            },
        }
        clips = build_video_track(
            chapters=[chapter],
            proxy_path="proxy.mp4",
            proxy_duration_sec=120.0,
            cut_offset_sec=0.0,
            logger=_logger,
        )
        seg2_clips = [c for c in clips if c["narration_anchor"] == "s2"]
        self.assertTrue(seg2_clips)
        self.assertAlmostEqual(cast(float, seg2_clips[0]["in_point"]), 30.0)


class TestBuildVideoTrack(unittest.TestCase):
    def _chapter_with_shots(self, shots: list[JsonDict]) -> JsonDict:
        return {
            "chapter_id": "ch_001",
            "chapter_label": "Ch1",
            "emotion_arc": "tension",
            "segment_ids": ["s1"],
            "segments": [{"id": "s1", "offset_sec": 0.0, "duration_sec": 10.0}],
            "shots": shots,
        }

    def test_basic_video_clips(self) -> None:
        shots: list[JsonDict] = [
            {"shot_id": "sh1", "in_point": 0.0, "out_point": 5.0, "source": "scene_index"},
            {"shot_id": "sh2", "in_point": 5.0, "out_point": 10.0, "source": "scene_index"},
        ]
        chapters = [self._chapter_with_shots(shots)]
        clips = build_video_track(
            chapters=chapters,
            proxy_path="proxy.mp4",
            proxy_duration_sec=120.0,
            cut_offset_sec=0.3,
            logger=_logger,
        )
        self.assertGreater(len(clips), 0)
        self.assertEqual(clips[0]["track_id"], "video")
        self.assertAlmostEqual(cast(float, clips[0]["volume_db"]), -100.0)

    def test_empty_chapters_no_clips(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "ch_001",
                "chapter_label": "Ch1",
                "emotion_arc": "neutral",
                "segment_ids": [],
                "segments": [],
                "shots": [],
            }
        ]
        clips = build_video_track(
            chapters=chapters,
            proxy_path="proxy.mp4",
            proxy_duration_sec=120.0,
            cut_offset_sec=0.0,
            logger=_logger,
        )
        self.assertEqual(len(clips), 0)

    def test_proxy_looping_splits_clip(self) -> None:
        shots: list[JsonDict] = [
            {"shot_id": "sh1", "in_point": 55.0, "out_point": 65.0, "source": "proxy_continuous"},
        ]
        chapters: list[JsonDict] = [
            {
                "chapter_id": "ch_001",
                "chapter_label": "Ch1",
                "emotion_arc": "neutral",
                "segment_ids": ["s1"],
                "segments": [{"id": "s1", "offset_sec": 0.0, "duration_sec": 10.0}],
                "shots": shots,
            }
        ]
        clips = build_video_track(
            chapters=chapters,
            proxy_path="proxy.mp4",
            proxy_duration_sec=60.0,
            cut_offset_sec=0.0,
            logger=_logger,
        )
        self.assertEqual(len(clips), 2)
        self.assertAlmostEqual(cast(float, clips[1]["in_point"]), 0.0)

    def test_all_required_fields_present(self) -> None:
        shots: list[JsonDict] = [
            {"shot_id": "sh1", "in_point": 0.0, "out_point": 5.0, "source": "scene_index"},
        ]
        chapters = [self._chapter_with_shots(shots)]
        clips = build_video_track(
            chapters=chapters,
            proxy_path="proxy.mp4",
            proxy_duration_sec=120.0,
            cut_offset_sec=0.0,
            logger=_logger,
        )
        required = {
            "track_id",
            "clip_ref",
            "in_point",
            "out_point",
            "timeline_start",
            "timeline_end",
            "transition",
            "narration_anchor",
            "chapter_id",
            "volume_db",
        }
        self.assertEqual(set(clips[0].keys()), required)

    def test_long_source_window_is_trimmed_to_timeline_slot(self) -> None:
        shots: list[JsonDict] = [
            {"shot_id": "sh1", "in_point": 100.0, "out_point": 160.0, "source": "shot_plan"},
            {"shot_id": "sh2", "in_point": 200.0, "out_point": 260.0, "source": "shot_plan"},
        ]
        chapters = [self._chapter_with_shots(shots)]
        clips = build_video_track(
            chapters=chapters,
            proxy_path="proxy.mp4",
            proxy_duration_sec=500.0,
            cut_offset_sec=0.0,
            logger=_logger,
        )
        self.assertEqual(len(clips), 2)
        self.assertAlmostEqual(cast(float, clips[0]["timeline_end"]), 5.0)
        self.assertAlmostEqual(cast(float, clips[0]["in_point"]), 155.0)
        self.assertAlmostEqual(cast(float, clips[0]["out_point"]), 160.0)
        self.assertAlmostEqual(cast(float, clips[1]["timeline_end"]), 10.0)
        self.assertAlmostEqual(cast(float, clips[1]["in_point"]), 255.0)
        self.assertAlmostEqual(cast(float, clips[1]["out_point"]), 260.0)

    def test_huge_source_window_is_sampled_across_start_middle_and_end(self) -> None:
        shots: list[JsonDict] = [
            {"shot_id": "sh1", "in_point": 100.0, "out_point": 280.0, "source": "shot_plan"},
        ]
        chapters = [self._chapter_with_shots(shots)]
        clips = build_video_track(
            chapters=chapters,
            proxy_path="proxy.mp4",
            proxy_duration_sec=500.0,
            cut_offset_sec=0.0,
            logger=_logger,
        )
        self.assertEqual(len(clips), 3)
        self.assertGreater(cast(float, clips[0]["in_point"]), 100.0)
        self.assertGreater(cast(float, clips[1]["in_point"]), 180.0)
        self.assertGreater(cast(float, clips[2]["in_point"]), 260.0)
        self.assertAlmostEqual(cast(float, clips[2]["out_point"]), 280.0)

    def test_clip_before_positive_source_gap_uses_trailing_excerpt(self) -> None:
        shots: list[JsonDict] = [
            {"shot_id": "sh1", "in_point": 100.0, "out_point": 110.0, "source": "shot_plan"},
            {"shot_id": "sh2", "in_point": 130.0, "out_point": 135.0, "source": "shot_plan"},
        ]
        chapters = [self._chapter_with_shots(shots)]
        clips = build_video_track(
            chapters=chapters,
            proxy_path="proxy.mp4",
            proxy_duration_sec=500.0,
            cut_offset_sec=0.0,
            logger=_logger,
        )
        self.assertEqual(len(clips), 2)
        self.assertAlmostEqual(cast(float, clips[0]["in_point"]), 105.0)
        self.assertAlmostEqual(cast(float, clips[0]["out_point"]), 110.0)


def _vclip(tl_start: float, tl_end: float, in_pt: float, out_pt: float, idx: int = 0) -> JsonDict:
    return {
        "track_id": "video",
        "clip_ref": "proxy.mp4",
        "in_point": in_pt,
        "out_point": out_pt,
        "timeline_start": tl_start,
        "timeline_end": tl_end,
        "transition": "cut",
        "narration_anchor": f"s{idx}",
        "chapter_id": "ch_001",
        "volume_db": -100.0,
    }


class TestEnforceMonotonicSource(unittest.TestCase):
    def test_no_overlap_no_change(self) -> None:
        clips = [
            _vclip(0, 5, 0.0, 5.0, 0),
            _vclip(5, 10, 5.0, 10.0, 1),
            _vclip(10, 15, 10.0, 15.0, 2),
        ]
        fixes = enforce_monotonic_source(
            video_clips=clips, proxy_duration_sec=120.0, logger=_logger
        )
        self.assertEqual(fixes, 0)

    def test_overlapping_sources_fixed(self) -> None:
        clips = [
            _vclip(0, 5, 0.0, 8.0, 0),
            _vclip(5, 10, 3.0, 11.0, 1),
            _vclip(10, 15, 6.0, 14.0, 2),
        ]
        fixes = enforce_monotonic_source(
            video_clips=clips, proxy_duration_sec=120.0, logger=_logger
        )
        self.assertGreater(fixes, 0)
        for i in range(1, len(clips)):
            self.assertGreaterEqual(
                cast(float, clips[i]["in_point"]),
                cast(float, clips[i - 1]["out_point"]) - 0.001,
            )

    def test_idempotent_second_pass(self) -> None:
        clips = [
            _vclip(0, 4, 0.0, 7.0, 0),
            _vclip(4, 8, 2.0, 9.0, 1),
        ]
        _ = enforce_monotonic_source(video_clips=clips, proxy_duration_sec=120.0, logger=_logger)
        second_fixes = enforce_monotonic_source(
            video_clips=clips, proxy_duration_sec=120.0, logger=_logger
        )
        self.assertEqual(second_fixes, 0)

    def test_proxy_boundary_respected(self) -> None:
        clips = [
            _vclip(0, 5, 50.0, 58.0, 0),
            _vclip(5, 10, 55.0, 62.0, 1),
        ]
        _ = enforce_monotonic_source(video_clips=clips, proxy_duration_sec=65.0, logger=_logger)
        self.assertLessEqual(cast(float, clips[1]["out_point"]), 65.0)
        self.assertGreaterEqual(
            cast(float, clips[1]["in_point"]), cast(float, clips[0]["out_point"]) - 0.001
        )


class TestClampSourceToNarrativeEnd(unittest.TestCase):
    def test_clamps_tail_clip_inside_narrative_end(self) -> None:
        clips = [
            _vclip(0, 5, 730.0, 739.0, 0),
            _vclip(5, 10, 739.0, 748.0, 1),
        ]

        fixes = clamp_source_to_narrative_end(
            video_clips=clips,
            narrative_end_sec=744.08,
        )

        self.assertEqual(fixes, 1)
        self.assertAlmostEqual(cast(float, clips[1]["out_point"]), 744.08)
        self.assertLessEqual(cast(float, clips[1]["in_point"]), 744.08)

    def test_removes_clip_entirely_beyond_narrative_end(self) -> None:
        clips = [
            _vclip(0, 5, 700.0, 710.0, 0),
            _vclip(5, 10, 750.0, 760.0, 1),
            _vclip(10, 15, 800.0, 810.0, 2),
        ]
        fixes = clamp_source_to_narrative_end(
            video_clips=clips,
            narrative_end_sec=744.0,
        )
        self.assertEqual(fixes, 2)
        self.assertEqual(len(clips), 1)
        self.assertAlmostEqual(cast(float, clips[0]["in_point"]), 700.0)

    def test_clamp_preserves_in_point(self) -> None:
        clips = [
            _vclip(0, 6, 730.0, 750.0, 0),
        ]
        clamp_source_to_narrative_end(video_clips=clips, narrative_end_sec=744.0)
        self.assertAlmostEqual(cast(float, clips[0]["in_point"]), 730.0)
        self.assertAlmostEqual(cast(float, clips[0]["out_point"]), 744.0)


class TestEnforceMonotonicSourceSentenceAligned(unittest.TestCase):
    def test_fixes_sentence_aligned_clips(self) -> None:
        clips = [
            _vclip(0, 5, 0.0, 50.0, 0),
            {**_vclip(5, 10, 20.0, 30.0, 1), "sentence_aligned": True},
            {**_vclip(10, 15, 10.0, 20.0, 2), "sentence_aligned": True},
        ]
        fixes = enforce_monotonic_source(
            video_clips=clips, proxy_duration_sec=120.0, logger=_logger
        )
        self.assertEqual(fixes, 2)
        self.assertGreaterEqual(cast(float, clips[1]["in_point"]), 50.0 - 0.001)
        self.assertGreaterEqual(
            cast(float, clips[2]["in_point"]), cast(float, clips[1]["out_point"]) - 0.001
        )

    def test_still_fixes_non_aligned_overlaps(self) -> None:
        clips = [
            _vclip(0, 5, 0.0, 50.0, 0),
            _vclip(5, 10, 20.0, 30.0, 1),
        ]
        fixes = enforce_monotonic_source(
            video_clips=clips, proxy_duration_sec=120.0, logger=_logger
        )
        self.assertEqual(fixes, 1)
        self.assertGreaterEqual(cast(float, clips[1]["in_point"]), 50.0 - 0.001)

    def test_fixes_cross_chapter_sentence_aligned_backward_overlap(self) -> None:
        clips = [
            {**_vclip(56.502, 61.272, 181.94, 186.71, 0), "sentence_aligned": True},
            {**_vclip(61.272, 64.018, 180.08, 182.826, 1), "sentence_aligned": True},
        ]
        fixes = enforce_monotonic_source(
            video_clips=clips, proxy_duration_sec=500.0, logger=_logger
        )
        self.assertEqual(fixes, 1)
        self.assertGreaterEqual(
            cast(float, clips[1]["in_point"]), cast(float, clips[0]["out_point"]) - 0.001
        )


class TestSplitLongClipsInheritsSentenceAligned(unittest.TestCase):
    def test_split_preserves_sentence_aligned_marker(self) -> None:
        split_long_clips_fn = cast(Callable[..., int], getattr(_layout, "split_long_clips"))
        clips = [
            {**_vclip(0, 20, 100.0, 120.0, 0), "sentence_aligned": True},
        ]
        splits = split_long_clips_fn(
            video_clips=clips,
            max_shot_duration_sec=8.0,
            proxy_duration_sec=500.0,
            logger=_logger,
        )
        self.assertGreater(splits, 0)
        self.assertGreater(len(clips), 1)
        for clip in clips:
            self.assertTrue(clip.get("sentence_aligned"), f"sub-clip lost sentence_aligned: {clip}")


if __name__ == "__main__":
    unittest.main()
