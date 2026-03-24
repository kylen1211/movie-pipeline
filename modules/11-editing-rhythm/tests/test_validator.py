from __future__ import annotations

# Author: Jimi

import importlib.util
import logging
import sys
import unittest
from pathlib import Path
from typing import Callable, cast

MODULE_ROOT = Path(__file__).resolve().parent.parent

JsonDict = dict[str, object]

spec = importlib.util.spec_from_file_location(
    "editing_validator", MODULE_ROOT / "lib" / "validator.py"
)
if spec is None or spec.loader is None:
    raise ImportError("Cannot load editing validator module")
_validator = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = _validator
spec.loader.exec_module(_validator)

rhythm_spec = importlib.util.spec_from_file_location(
    "editing_rhythm", MODULE_ROOT / "lib" / "rhythm.py"
)
if rhythm_spec is None or rhythm_spec.loader is None:
    raise ImportError("Cannot load editing rhythm module")
_rhythm = importlib.util.module_from_spec(rhythm_spec)
sys.modules[rhythm_spec.name] = _rhythm
rhythm_spec.loader.exec_module(_rhythm)

validate_edl = cast(
    Callable[..., tuple[JsonDict, list[str], bool, bool]], getattr(_validator, "validate_edl")
)
compute_rhythm_metrics = cast(
    Callable[..., JsonDict], getattr(_validator, "compute_rhythm_metrics")
)
compute_source_coverage_metrics = cast(
    Callable[..., JsonDict], getattr(_validator, "compute_source_coverage_metrics")
)
break_repetitive_duration_runs = cast(
    Callable[..., None], getattr(_rhythm, "_break_repetitive_duration_runs")
)

_logger = logging.getLogger("test_validator")


def _vclip(anchor: str, chapter_id: str, tl_start: float, tl_end: float) -> JsonDict:
    return {
        "track_id": "video",
        "clip_ref": "proxy.mp4",
        "in_point": 0.0,
        "out_point": round(tl_end - tl_start, 3),
        "timeline_start": tl_start,
        "timeline_end": tl_end,
        "transition": {"type": "cut", "duration": 0.0},
        "narration_anchor": anchor,
        "chapter_id": chapter_id,
        "volume_db": -100.0,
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


class TestValidateEdl(unittest.TestCase):
    def test_valid_edl_passes(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 5.0), _vclip("s2", "ch_001", 5.0, 10.0)]
        narration = [_nclip("s1", 0.0, 5.0), _nclip("s2", 5.0, 10.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001"}]
        summary, warnings, nr, fatal = validate_edl(
            video_clips=video,
            narration_clips=narration,
            chapters=chapters,
            segments_total=2,
            target_duration_sec=10.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        self.assertFalse(fatal)
        self.assertEqual(cast(int, summary["overlaps"]), 0)
        self.assertEqual(cast(int, summary["segments_covered"]), 2)

    def test_overlap_auto_fixed(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 6.0), _vclip("s2", "ch_001", 5.0, 10.0)]
        narration = [_nclip("s1", 0.0, 5.0), _nclip("s2", 5.0, 10.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001"}]
        summary, warnings, nr, fatal = validate_edl(
            video_clips=video,
            narration_clips=narration,
            chapters=chapters,
            segments_total=2,
            target_duration_sec=10.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        self.assertEqual(cast(int, summary["overlaps"]), 0)

    def test_duration_deviation_over_50_fatal(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 5.0)]
        narration = [_nclip("s1", 0.0, 5.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001"}]
        summary, warnings, nr, fatal = validate_edl(
            video_clips=video,
            narration_clips=narration,
            chapters=chapters,
            segments_total=1,
            target_duration_sec=100.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        self.assertTrue(fatal)

    def test_duration_deviation_over_30_needs_review(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 5.0)]
        narration = [_nclip("s1", 0.0, 5.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001"}]
        summary, warnings, nr, fatal = validate_edl(
            video_clips=video,
            narration_clips=narration,
            chapters=chapters,
            segments_total=1,
            target_duration_sec=8.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        self.assertTrue(nr)
        self.assertFalse(fatal)

    def test_invalid_in_out_removed(self) -> None:
        video = [
            _vclip("s1", "ch_001", 0.0, 5.0),
            {
                "track_id": "video",
                "clip_ref": "proxy.mp4",
                "in_point": 5.0,
                "out_point": 3.0,
                "timeline_start": 5.0,
                "timeline_end": 8.0,
                "transition": {"type": "cut", "duration": 0.0},
                "narration_anchor": "s2",
                "chapter_id": "ch_001",
                "volume_db": -100.0,
            },
        ]
        narration = [_nclip("s1", 0.0, 5.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001"}]
        validate_edl(
            video_clips=video,
            narration_clips=narration,
            chapters=chapters,
            segments_total=1,
            target_duration_sec=5.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        self.assertEqual(len(video), 1)

    def test_invalid_transition_degraded_to_cut(self) -> None:
        clip = _vclip("s1", "ch_001", 0.0, 5.0)
        clip["transition"] = {"type": "wipe", "duration": 0.5}
        video = [clip]
        narration = [_nclip("s1", 0.0, 5.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001"}]
        validate_edl(
            video_clips=video,
            narration_clips=narration,
            chapters=chapters,
            segments_total=1,
            target_duration_sec=5.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        self.assertEqual(cast(dict[str, object], video[0]["transition"])["type"], "cut")

    def test_gap_over_2s_warning(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 3.0), _vclip("s2", "ch_001", 6.0, 9.0)]
        narration = [_nclip("s1", 0.0, 3.0), _nclip("s2", 6.0, 9.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001"}]
        summary, warnings, nr, fatal = validate_edl(
            video_clips=video,
            narration_clips=narration,
            chapters=chapters,
            segments_total=2,
            target_duration_sec=9.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        self.assertEqual(cast(int, summary["gaps_over_2s"]), 0)
        self.assertAlmostEqual(cast(float, video[0]["timeline_end"]), 6.0)

    def test_source_overlap_is_fatal(self) -> None:
        video = [
            {
                **_vclip("s1", "ch_001", 0.0, 5.0),
                "in_point": 10.0,
                "out_point": 20.0,
            },
            {
                **_vclip("s1", "ch_001", 5.0, 10.0),
                "in_point": 15.0,
                "out_point": 25.0,
            },
        ]
        narration = [_nclip("s1", 0.0, 10.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001"}]
        summary, warnings, nr, fatal = validate_edl(
            video_clips=video,
            narration_clips=narration,
            chapters=chapters,
            segments_total=1,
            target_duration_sec=10.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        self.assertEqual(cast(int, summary["source_overlaps"]), 1)
        self.assertTrue(fatal)
        self.assertTrue(any("source-range overlaps" in warning for warning in warnings))

    def test_invalid_clip_removal_refills_gap(self) -> None:
        video = [
            _vclip("s1", "ch_001", 0.0, 3.0),
            cast(
                JsonDict,
                {
                    "track_id": "video",
                    "clip_ref": "proxy.mp4",
                    "in_point": 10.0,
                    "out_point": 9.0,
                    "timeline_start": 3.0,
                    "timeline_end": 6.0,
                    "transition": {"type": "cut", "duration": 0.0},
                    "narration_anchor": "s1",
                    "chapter_id": "ch_001",
                    "volume_db": -100.0,
                },
            ),
            _vclip("s1", "ch_001", 6.0, 9.0),
        ]
        narration = [_nclip("s1", 0.0, 9.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001"}]
        summary, warnings, nr, fatal = validate_edl(
            video_clips=video,
            narration_clips=narration,
            chapters=chapters,
            segments_total=1,
            target_duration_sec=9.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        self.assertEqual(cast(int, summary["gaps_over_2s"]), 0)
        self.assertAlmostEqual(cast(float, video[0]["timeline_end"]), 6.0)


class TestComputeRhythmMetrics(unittest.TestCase):
    def test_basic_metrics(self) -> None:
        video = [_vclip("s1", "ch_001", 0.0, 3.0), _vclip("s2", "ch_001", 3.0, 7.0)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001", "segment_ids": ["s1", "s2"]}]
        metrics = compute_rhythm_metrics(video_clips=video, chapters=chapters)
        self.assertIn("per_chapter", metrics)
        self.assertIn("global_avg_shot_duration_sec", metrics)
        self.assertIn("structural_continuity", metrics)
        per_ch = cast(list[JsonDict], metrics["per_chapter"])
        self.assertEqual(len(per_ch), 1)
        self.assertEqual(per_ch[0]["shot_count"], 2)

    def test_empty_clips(self) -> None:
        metrics = compute_rhythm_metrics(video_clips=[], chapters=[])
        self.assertEqual(cast(float, metrics["global_avg_shot_duration_sec"]), 0.0)

    def test_consecutive_same_duration(self) -> None:
        video = [_vclip("s1", "ch_001", float(i * 3), float(i * 3 + 3)) for i in range(5)]
        chapters: list[JsonDict] = [{"chapter_id": "ch_001", "segment_ids": ["s1"]}]
        metrics = compute_rhythm_metrics(video_clips=video, chapters=chapters)
        self.assertEqual(cast(int, metrics["max_consecutive_same_duration"]), 5)

    def test_structural_continuity_metrics(self) -> None:
        video = [
            {
                **_vclip("seg_001", "ch_001", 0.0, 2.0),
                "in_point": 0.0,
                "out_point": 2.0,
                "transition": {"type": "cut", "duration": 0.0},
            },
            {
                **_vclip("seg_002", "ch_001", 2.0, 5.0),
                "in_point": 2.0,
                "out_point": 5.0,
                "transition": {"type": "cut", "duration": 0.0},
            },
            {
                **_vclip("seg_003", "ch_002", 5.0, 7.0),
                "in_point": 15.0,
                "out_point": 17.0,
                "transition": {"type": "dissolve", "duration": 0.5},
            },
            {
                **_vclip("seg_004", "ch_002", 7.0, 10.0),
                "in_point": 17.0,
                "out_point": 20.0,
                "transition": {"type": "fade_out", "duration": 0.3},
            },
        ]
        chapters: list[JsonDict] = [
            {
                "chapter_id": "ch_001",
                "segment_ids": ["seg_001", "seg_002"],
                "segment_shots_map": {
                    "seg_001": [{"route": "subtitle_anchor"}],
                    "seg_002": [{"route": "fallback_timeline"}],
                },
            },
            {
                "chapter_id": "ch_002",
                "segment_ids": ["seg_003", "seg_004"],
                "segment_shots_map": {
                    "seg_003": [{"sentence_aligned": True}],
                    "seg_004": [{"route": "fallback_timeline"}],
                },
            },
        ]

        metrics = compute_rhythm_metrics(
            video_clips=video,
            chapters=chapters,
            source_coverage_metrics={"trailing_source_gap_sec": 4.0},
        )

        structural = cast(JsonDict, metrics["structural_continuity"])
        self.assertEqual(cast(float, structural["transition_bridge_gap_sec"]), 10.0)
        self.assertEqual(cast(int, structural["jump_outlier_count"]), 0)
        self.assertEqual(cast(int, structural["pacing_run_length_max"]), 1)
        self.assertEqual(cast(float, structural["keybeat_literal_alignment_rate"]), 50.0)
        self.assertGreater(cast(float, structural["ending_sequence_closure_score"]), 0.0)
        boundaries = cast(list[JsonDict], structural["chapter_boundaries"])
        self.assertEqual(len(boundaries), 1)


class TestComputeSourceCoverageMetrics(unittest.TestCase):
    def test_merges_source_windows_and_computes_gaps(self) -> None:
        video = [
            {**_vclip("s1", "ch_001", 0.0, 3.0), "in_point": 0.0, "out_point": 10.0},
            {**_vclip("s2", "ch_001", 3.0, 6.0), "in_point": 10.0, "out_point": 20.0},
            {**_vclip("s3", "ch_001", 6.0, 9.0), "in_point": 40.0, "out_point": 50.0},
        ]

        metrics = compute_source_coverage_metrics(video_clips=video, total_duration_sec=100.0)

        self.assertEqual(cast(float, metrics["source_coverage_sec"]), 30.0)
        self.assertEqual(cast(float, metrics["max_source_gap_sec"]), 50.0)
        self.assertEqual(cast(float, metrics["trailing_source_gap_sec"]), 50.0)
        self.assertEqual(cast(float, metrics["source_end_sec"]), 50.0)

    def test_empty_source_coverage_metrics(self) -> None:
        metrics = compute_source_coverage_metrics(video_clips=[], total_duration_sec=100.0)
        self.assertEqual(cast(float, metrics["source_coverage_pct"]), 0.0)
        self.assertEqual(cast(float, metrics["max_source_gap_sec"]), 0.0)

    def test_uses_narrative_end_sec_when_credits_tail_is_excluded(self) -> None:
        video = [
            {**_vclip("s1", "ch_001", 0.0, 3.0), "in_point": 700.0, "out_point": 710.0},
            {**_vclip("s2", "ch_001", 3.0, 6.0), "in_point": 710.0, "out_point": 744.0},
            {**_vclip("s3", "ch_001", 6.0, 9.0), "in_point": 820.0, "out_point": 860.0},
        ]

        metrics = compute_source_coverage_metrics(
            video_clips=video,
            total_duration_sec=888.0,
            narrative_end_sec=744.08,
        )

        self.assertEqual(cast(float, metrics["source_end_sec"]), 744.0)
        self.assertLess(cast(float, metrics["trailing_source_gap_sec"]), 1.0)


class TestRhythmRunBreaking(unittest.TestCase):
    def test_breaks_long_repetitive_duration_run(self) -> None:
        clips = [_vclip("s1", "ch_001", float(i * 3), float(i * 3 + 3)) for i in range(8)]

        break_repetitive_duration_runs(clips, min_dur=1.0, max_dur=8.0)

        durations = [
            round(cast(float, clip["timeline_end"]) - cast(float, clip["timeline_start"]), 3)
            for clip in clips
        ]
        self.assertGreater(len(set(durations)), 3)
        longest_run = 1
        current_run = 1
        for idx in range(1, len(durations)):
            if abs(durations[idx] - durations[idx - 1]) <= 0.35:
                current_run += 1
                longest_run = max(longest_run, current_run)
            else:
                current_run = 1
        self.assertLess(longest_run, 4)

    def test_structural_pacing_run_resets_after_large_source_jump(self) -> None:
        video = [
            {**_vclip("s1", "ch_001", 0.0, 4.0), "in_point": 0.0, "out_point": 4.0},
            {**_vclip("s1", "ch_001", 4.0, 8.0), "in_point": 4.0, "out_point": 8.0},
            {**_vclip("s1", "ch_001", 8.0, 12.0), "in_point": 48.0, "out_point": 52.0},
            {**_vclip("s1", "ch_001", 12.0, 16.0), "in_point": 52.0, "out_point": 56.0},
        ]

        metrics = compute_rhythm_metrics(video_clips=video, chapters=[{"chapter_id": "ch_001"}])
        structural = cast(JsonDict, metrics["structural_continuity"])
        self.assertEqual(cast(int, structural["pacing_run_length_max"]), 2)

    def test_structural_pacing_run_breaks_on_accumulated_duration_drift(self) -> None:
        durations = [4.03, 3.75, 3.56, 3.45, 3.42, 3.41, 3.40, 3.39, 3.38]
        video: list[JsonDict] = []
        timeline = 0.0
        source = 100.0
        for duration in durations:
            video.append(
                {
                    **_vclip("seg_003", "ch_003", timeline, timeline + duration),
                    "in_point": source,
                    "out_point": source + duration,
                }
            )
            timeline += duration
            source += duration + 0.1

        metrics = compute_rhythm_metrics(video_clips=video, chapters=[{"chapter_id": "ch_003"}])
        structural = cast(JsonDict, metrics["structural_continuity"])
        self.assertLessEqual(cast(int, structural["pacing_run_length_max"]), 6)

    def test_ending_closure_uses_ending_local_jump_signal(self) -> None:
        video = [
            {**_vclip("seg_001", "ch_001", 0.0, 5.0), "in_point": 0.0, "out_point": 5.0},
            {**_vclip("seg_004", "ch_004", 5.0, 9.0), "in_point": 100.0, "out_point": 104.0},
            {**_vclip("seg_004", "ch_004", 9.0, 13.0), "in_point": 104.0, "out_point": 108.0},
            {
                **_vclip("seg_004", "ch_004", 13.0, 17.0),
                "in_point": 108.0,
                "out_point": 112.0,
                "transition": {"type": "fade_out", "duration": 0.3},
            },
        ]
        chapters: list[JsonDict] = [
            {
                "chapter_id": "ch_001",
                "segment_ids": ["seg_001"],
                "segment_shots_map": {"seg_001": [{}]},
            },
            {
                "chapter_id": "ch_004",
                "segment_ids": ["seg_004"],
                "segment_shots_map": {"seg_004": [{}]},
            },
        ]
        metrics = compute_rhythm_metrics(
            video_clips=video,
            chapters=chapters,
            source_coverage_metrics={"trailing_source_gap_sec": 18.0},
        )
        structural = cast(JsonDict, metrics["structural_continuity"])
        self.assertGreaterEqual(cast(float, structural["ending_sequence_closure_score"]), 0.6)

    def test_break_repetitive_duration_run_applies_stronger_dispersion_for_long_run(self) -> None:
        clips = [_vclip("s1", "ch_003", float(i * 4), float(i * 4 + 4)) for i in range(12)]

        break_repetitive_duration_runs(clips, min_dur=1.0, max_dur=8.0)

        durations = [
            round(cast(float, clip["timeline_end"]) - cast(float, clip["timeline_start"]), 3)
            for clip in clips
        ]
        longest_run = 1
        current_run = 1
        for idx in range(1, len(durations)):
            if abs(durations[idx] - durations[idx - 1]) <= 0.35:
                current_run += 1
                longest_run = max(longest_run, current_run)
            else:
                current_run = 1
        self.assertLess(longest_run, 7)


if __name__ == "__main__":
    unittest.main()
