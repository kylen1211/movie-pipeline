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

_mapper = importlib.import_module("lib.mapper")

apply_shot_plan_to_chapters = cast(
    Callable[..., None], getattr(_mapper, "apply_shot_plan_to_chapters")
)
map_segments_to_chapters = cast(
    Callable[..., tuple[list[JsonDict], bool]], getattr(_mapper, "map_segments_to_chapters")
)
select_shots_for_chapters = cast(Callable[..., None], getattr(_mapper, "select_shots_for_chapters"))

_logger = logging.getLogger("test_mapper")


def _seg(sid: str, offset: float, duration: float) -> JsonDict:
    return {"id": sid, "offset_sec": offset, "duration_sec": duration, "emotion_label": "neutral"}


def _beat_sheet(chapters: list[JsonDict]) -> JsonDict:
    return {"chapters": chapters}


def _chapter(
    cid: str, label: str, words: int, arc: str = "tension", seq_range: list[str] | None = None
) -> JsonDict:
    ch: JsonDict = {
        "chapter_id": cid,
        "chapter_label": label,
        "target_words": words,
        "emotion_arc": arc,
    }
    if seq_range is not None:
        ch["sequence_id_range"] = seq_range
    return ch


def _scene_index(sequences: list[JsonDict]) -> JsonDict:
    return {"sequences": sequences}


class TestMapSegmentsToChapters(unittest.TestCase):
    def test_no_beat_sheet_single_chapter(self) -> None:
        segs = [_seg("s1", 0.0, 5.0), _seg("s2", 5.0, 5.0)]
        chapters, nr = map_segments_to_chapters(segments=segs, beat_sheet=None, logger=_logger)
        self.assertEqual(len(chapters), 1)
        self.assertTrue(nr)
        self.assertEqual(chapters[0]["chapter_id"], "ch_001")
        self.assertEqual(chapters[0]["emotion_arc"], "neutral")
        self.assertEqual(len(cast(list[str], chapters[0]["segment_ids"])), 2)

    def test_beat_sheet_distributes_by_words(self) -> None:
        segs = [_seg(f"s{i}", float(i * 5), 5.0) for i in range(4)]
        bs = _beat_sheet([_chapter("c1", "Ch1", 100), _chapter("c2", "Ch2", 100)])
        chapters, _ = map_segments_to_chapters(segments=segs, beat_sheet=bs, logger=_logger)
        self.assertEqual(len(chapters), 2)
        total_assigned = sum(len(cast(list[str], ch["segment_ids"])) for ch in chapters)
        self.assertEqual(total_assigned, 4)

    def test_empty_chapters_fallback(self) -> None:
        segs = [_seg("s1", 0.0, 5.0)]
        bs = _beat_sheet([])
        chapters, nr = map_segments_to_chapters(segments=segs, beat_sheet=bs, logger=_logger)
        self.assertEqual(len(chapters), 1)
        self.assertTrue(nr)

    def test_invalid_emotion_arc_defaults_neutral(self) -> None:
        segs = [_seg("s1", 0.0, 5.0)]
        bs = _beat_sheet([_chapter("c1", "Ch1", 100, arc="invalid_arc")])
        chapters, _ = map_segments_to_chapters(segments=segs, beat_sheet=bs, logger=_logger)
        self.assertEqual(chapters[0]["emotion_arc"], "neutral")

    def test_single_segment(self) -> None:
        segs = [_seg("s1", 0.0, 10.0)]
        chapters, _ = map_segments_to_chapters(segments=segs, beat_sheet=None, logger=_logger)
        self.assertEqual(len(chapters), 1)
        self.assertEqual(len(cast(list[JsonDict], chapters[0]["segments"])), 1)

    def test_explicit_chapter_ids_are_respected(self) -> None:
        segs = [
            {
                "id": "s1",
                "offset_sec": 0.0,
                "duration_sec": 5.0,
                "emotion_label": "neutral",
                "chapter_id": "ch_001",
                "chapter_label": "Opening",
                "sequence_id_range": ["seq1"],
            },
            {
                "id": "s2",
                "offset_sec": 5.0,
                "duration_sec": 5.0,
                "emotion_label": "neutral",
                "chapter_id": "ch_002",
                "chapter_label": "Conflict",
                "sequence_id_range": ["seq2"],
            },
        ]
        bs = _beat_sheet(
            [
                _chapter("ch_001", "Opening", 100, seq_range=["seq1"]),
                _chapter("ch_002", "Conflict", 100, seq_range=["seq2"]),
            ]
        )

        chapters, nr = map_segments_to_chapters(segments=segs, beat_sheet=bs, logger=_logger)

        self.assertFalse(nr)
        self.assertEqual([str(ch["chapter_id"]) for ch in chapters], ["ch_001", "ch_002"])
        self.assertEqual(cast(list[str], chapters[0]["segment_ids"]), ["s1"])
        self.assertEqual(cast(list[str], chapters[0]["sequence_id_range"]), ["seq1"])


class TestSelectShotsForChapters(unittest.TestCase):
    def test_shots_from_scene_index(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "c1",
                "chapter_label": "Ch1",
                "emotion_arc": "tension",
                "segment_ids": ["s1"],
                "segments": [_seg("s1", 0.0, 10.0)],
                "sequence_id_range": ["seq1"],
            }
        ]
        si = _scene_index(
            [
                {
                    "id": "seq1",
                    "shots": [
                        {"id": "sh1", "timecode_in": 0.0, "timecode_out": 5.0},
                        {"id": "sh2", "timecode_in": 5.0, "timecode_out": 10.0},
                    ],
                }
            ]
        )
        select_shots_for_chapters(
            chapters=chapters,
            scene_index=si,
            proxy_path="proxy.mp4",
            proxy_duration_sec=120.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        shots = cast(list[JsonDict], chapters[0]["shots"])
        self.assertEqual(len(shots), 2)
        self.assertEqual(shots[0]["source"], "scene_index")

    def test_fallback_proxy_continuous(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "c1",
                "chapter_label": "Ch1",
                "emotion_arc": "neutral",
                "segment_ids": ["s1"],
                "segments": [_seg("s1", 0.0, 15.0)],
            }
        ]
        si = _scene_index([])
        select_shots_for_chapters(
            chapters=chapters,
            scene_index=si,
            proxy_path="proxy.mp4",
            proxy_duration_sec=120.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        shots = cast(list[JsonDict], chapters[0]["shots"])
        self.assertGreater(len(shots), 0)
        self.assertEqual(shots[0]["source"], "proxy_continuous")


class TestApplyShotPlanToChapters(unittest.TestCase):
    def test_shot_plan_metadata_is_preserved_per_segment(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "ch_001",
                "chapter_label": "Ch1",
                "emotion_arc": "tension",
                "segment_ids": ["s1"],
                "segments": [_seg("s1", 0.0, 10.0)],
            }
        ]
        shot_plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "s1",
                    "shots": [
                        {
                            "shot_id": "sh1",
                            "in_point": 0.0,
                            "out_point": 5.0,
                            "route": "beat_anchor",
                            "match_details": {"beat_type": "hook"},
                        }
                    ],
                }
            ]
        }

        apply_shot_plan_to_chapters(chapters=chapters, shot_plan=shot_plan, logger=_logger)

        segment_shots_map = cast(dict[str, list[JsonDict]], chapters[0]["segment_shots_map"])
        shot = segment_shots_map["s1"][0]
        self.assertEqual(shot["route"], "beat_anchor")
        self.assertEqual(cast(JsonDict, shot["match_details"])["beat_type"], "hook")

    def test_shot_plan_prefers_largest_continuous_cluster_per_segment(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "ch_001",
                "chapter_label": "Ch1",
                "emotion_arc": "tension",
                "segment_ids": ["s1"],
                "segments": [_seg("s1", 0.0, 10.0)],
            }
        ]
        shot_plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "s1",
                    "shots": [
                        {"shot_id": "sh1", "in_point": 10.0, "out_point": 18.0, "confidence": 0.35},
                        {"shot_id": "sh2", "in_point": 18.0, "out_point": 28.0, "confidence": 0.35},
                        {
                            "shot_id": "sh3",
                            "in_point": 240.0,
                            "out_point": 248.0,
                            "confidence": 0.9,
                        },
                    ],
                }
            ]
        }

        apply_shot_plan_to_chapters(chapters=chapters, shot_plan=shot_plan, logger=_logger)

        segment_shots_map = cast(dict[str, list[JsonDict]], chapters[0]["segment_shots_map"])
        selected_ids = [str(item["shot_id"]) for item in segment_shots_map["s1"]]
        self.assertEqual(selected_ids, ["sh1", "sh2"])

    def test_shot_plan_breaks_continuity_ties_by_confidence(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "ch_001",
                "chapter_label": "Ch1",
                "emotion_arc": "tension",
                "segment_ids": ["s1"],
                "segments": [_seg("s1", 0.0, 10.0)],
            }
        ]
        shot_plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "s1",
                    "shots": [
                        {"shot_id": "sh1", "in_point": 10.0, "out_point": 18.0, "confidence": 0.2},
                        {"shot_id": "sh2", "in_point": 18.0, "out_point": 26.0, "confidence": 0.2},
                        {
                            "shot_id": "sh3",
                            "in_point": 200.0,
                            "out_point": 208.0,
                            "confidence": 0.8,
                        },
                        {
                            "shot_id": "sh4",
                            "in_point": 208.0,
                            "out_point": 216.0,
                            "confidence": 0.8,
                        },
                    ],
                }
            ]
        }

        apply_shot_plan_to_chapters(chapters=chapters, shot_plan=shot_plan, logger=_logger)

        segment_shots_map = cast(dict[str, list[JsonDict]], chapters[0]["segment_shots_map"])
        selected_ids = [str(item["shot_id"]) for item in segment_shots_map["s1"]]
        self.assertEqual(selected_ids, ["sh3", "sh4"])

    def test_shot_plan_preserves_isolated_high_confidence_checkpoint_shot(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "ch_001",
                "chapter_label": "Ch1",
                "emotion_arc": "tension",
                "segment_ids": ["s1"],
                "segments": [_seg("s1", 0.0, 10.0)],
            }
        ]
        shot_plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "s1",
                    "shots": [
                        {"shot_id": "sh1", "in_point": 10.0, "out_point": 18.0, "confidence": 0.35},
                        {"shot_id": "sh2", "in_point": 18.0, "out_point": 28.0, "confidence": 0.35},
                        {
                            "shot_id": "sh3",
                            "in_point": 200.0,
                            "out_point": 208.0,
                            "confidence": 0.92,
                            "route": "subtitle_anchor",
                        },
                    ],
                }
            ]
        }

        apply_shot_plan_to_chapters(chapters=chapters, shot_plan=shot_plan, logger=_logger)

        segment_shots_map = cast(dict[str, list[JsonDict]], chapters[0]["segment_shots_map"])
        selected_ids = [str(item["shot_id"]) for item in segment_shots_map["s1"]]
        self.assertEqual(selected_ids, ["sh1", "sh2", "sh3"])

    def test_shot_plan_trims_credit_tail_after_narrative_end(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "ch_004",
                "chapter_label": "Ending",
                "emotion_arc": "calm",
                "segment_ids": ["s4"],
                "segments": [_seg("s4", 0.0, 10.0)],
            }
        ]
        shot_plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "s4",
                    "shots": [
                        {
                            "shot_id": "sh1",
                            "in_point": 710.04,
                            "out_point": 744.08,
                            "confidence": 0.35,
                        },
                        {
                            "shot_id": "sh2",
                            "in_point": 744.08,
                            "out_point": 882.72,
                            "confidence": 0.35,
                        },
                    ],
                }
            ]
        }

        apply_shot_plan_to_chapters(
            chapters=chapters,
            shot_plan=shot_plan,
            narrative_end_sec=744.08,
            logger=_logger,
        )

        segment_shots_map = cast(dict[str, list[JsonDict]], chapters[0]["segment_shots_map"])
        selected_ids = [str(item["shot_id"]) for item in segment_shots_map["s4"]]
        self.assertEqual(selected_ids, ["sh1_tail1", "sh1_tail2"])

    def test_shot_plan_splits_long_terminal_narrative_shot(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "ch_004",
                "chapter_label": "Ending",
                "emotion_arc": "calm",
                "segment_ids": ["s4"],
                "segments": [_seg("s4", 0.0, 10.0)],
            }
        ]
        shot_plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "s4",
                    "shots": [
                        {
                            "shot_id": "sh1",
                            "in_point": 710.04,
                            "out_point": 744.08,
                            "confidence": 0.35,
                        },
                    ],
                }
            ]
        }

        apply_shot_plan_to_chapters(
            chapters=chapters,
            shot_plan=shot_plan,
            narrative_end_sec=744.08,
            logger=_logger,
        )

        segment_shots_map = cast(dict[str, list[JsonDict]], chapters[0]["segment_shots_map"])
        selected_ids = [str(item["shot_id"]) for item in segment_shots_map["s4"]]
        self.assertEqual(selected_ids, ["sh1_tail1", "sh1_tail2"])

    def test_empty_segments_no_shots(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "c1",
                "chapter_label": "Ch1",
                "emotion_arc": "neutral",
                "segment_ids": [],
                "segments": [],
            }
        ]
        si = _scene_index([])
        select_shots_for_chapters(
            chapters=chapters,
            scene_index=si,
            proxy_path="proxy.mp4",
            proxy_duration_sec=120.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        self.assertEqual(cast(list[JsonDict], chapters[0]["shots"]), [])

    def test_missing_sequence_id_fallback(self) -> None:
        chapters: list[JsonDict] = [
            {
                "chapter_id": "c1",
                "chapter_label": "Ch1",
                "emotion_arc": "tension",
                "segment_ids": ["s1"],
                "segments": [_seg("s1", 0.0, 10.0)],
                "sequence_id_range": ["nonexistent"],
            }
        ]
        si = _scene_index([{"id": "seq1", "shots": []}])
        select_shots_for_chapters(
            chapters=chapters,
            scene_index=si,
            proxy_path="proxy.mp4",
            proxy_duration_sec=120.0,
            min_shot_duration_sec=1.0,
            max_shot_duration_sec=8.0,
            logger=_logger,
        )
        shots = cast(list[JsonDict], chapters[0]["shots"])
        self.assertGreater(len(shots), 0)
        self.assertEqual(shots[0]["source"], "proxy_continuous")


class TestSentenceAlignedPropagation(unittest.TestCase):
    def test_sentence_aligned_flag_propagated_to_shots(self) -> None:
        chapters = [
            {
                "chapter_id": "ch_001",
                "chapter_label": "Test",
                "timeline_start": 0.0,
                "timeline_end": 10.0,
                "segment_ids": ["s1"],
                "segments": [_seg("s1", 0.0, 10.0)],
                "emotion_arc": "tension",
            }
        ]
        shot_plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "s1",
                    "sentence_aligned": True,
                    "shots": [
                        {
                            "shot_id": "sh1",
                            "in_point": 50.0,
                            "out_point": 55.0,
                            "confidence": 0.9,
                            "route": "subtitle_anchor",
                        },
                        {
                            "shot_id": "sh2",
                            "in_point": 20.0,
                            "out_point": 25.0,
                            "confidence": 0.8,
                            "route": "subtitle_anchor",
                        },
                    ],
                }
            ]
        }
        apply_shot_plan_to_chapters(shot_plan=shot_plan, chapters=chapters, logger=_logger)
        shots = cast(list[JsonDict], chapters[0]["shots"])
        self.assertEqual(len(shots), 2)
        for shot in shots:
            self.assertTrue(shot.get("sentence_aligned"), f"shot missing sentence_aligned: {shot}")

    def test_sentence_aligned_preserves_non_monotonic_order(self) -> None:
        chapters = [
            {
                "chapter_id": "ch_001",
                "chapter_label": "Test",
                "timeline_start": 0.0,
                "timeline_end": 10.0,
                "segment_ids": ["s1"],
                "segments": [_seg("s1", 0.0, 10.0)],
                "emotion_arc": "tension",
            }
        ]
        shot_plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "s1",
                    "sentence_aligned": True,
                    "shots": [
                        {
                            "shot_id": "sh1",
                            "in_point": 80.0,
                            "out_point": 85.0,
                            "confidence": 0.9,
                            "route": "subtitle_anchor",
                        },
                        {
                            "shot_id": "sh2",
                            "in_point": 30.0,
                            "out_point": 35.0,
                            "confidence": 0.8,
                            "route": "subtitle_anchor",
                        },
                        {
                            "shot_id": "sh3",
                            "in_point": 50.0,
                            "out_point": 55.0,
                            "confidence": 0.7,
                            "route": "subtitle_anchor",
                        },
                    ],
                }
            ]
        }
        apply_shot_plan_to_chapters(shot_plan=shot_plan, chapters=chapters, logger=_logger)
        shots = cast(list[JsonDict], chapters[0]["shots"])
        in_points = [cast(float, s["in_point"]) for s in shots]
        self.assertEqual(in_points, [80.0, 30.0, 50.0])


if __name__ == "__main__":
    _ = unittest.main()
