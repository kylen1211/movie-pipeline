from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

JsonDict = dict[str, object]

planner = importlib.import_module("lib.planner")
compute_generation_params = cast(
    Callable[[JsonDict, object | None], object], getattr(planner, "compute_generation_params")
)


class TestPlanner(unittest.TestCase):
    def test_beat_sheet_chapters_drive_segment_plan(self) -> None:
        params: JsonDict = {
            "target_duration_min": 5.0,
            "target_wpm": 150,
            "segment_target_words": 200,
            "language": "en",
        }
        beat_sheet: JsonDict = {
            "chapters": [
                {
                    "chapter_id": "ch_001",
                    "chapter_label": "Opening",
                    "section": "opening",
                    "target_words": 300,
                    "segment_goal": "Set up the wandering and bond.",
                    "sequence_id_range": ["seq_001", "seq_002"],
                    "time_range": {"start": 0.0, "end": 60.0},
                },
                {
                    "chapter_id": "ch_002",
                    "chapter_label": "Conflict",
                    "section": "climax",
                    "target_words": 100,
                    "segment_goal": "Introduce the attack.",
                    "sequence_id_range": ["seq_003"],
                    "time_range": {"start": 60.0, "end": 90.0},
                },
            ]
        }

        result = compute_generation_params(params, beat_sheet)
        segment_plan = cast(list[JsonDict], getattr(result, "segment_plan"))

        self.assertEqual(len(segment_plan), 2)
        self.assertEqual(segment_plan[0]["chapter_id"], "ch_001")
        self.assertEqual(segment_plan[0]["section"], "opening")
        self.assertEqual(segment_plan[0]["sequence_id_range"], ["seq_001", "seq_002"])
        self.assertEqual(segment_plan[0]["time_range"], {"start": 0.0, "end": 60.0})
        self.assertGreater(
            cast(int, segment_plan[0]["target_words"]), cast(int, segment_plan[1]["target_words"])
        )

    def test_optional_strong_constraints_are_carried_from_beat_sheet(self) -> None:
        params: JsonDict = {
            "target_duration_min": 5.0,
            "target_wpm": 150,
            "segment_target_words": 200,
            "language": "en",
        }
        beat_sheet: JsonDict = {
            "chapters": [
                {
                    "chapter_id": "ch_001",
                    "chapter_label": "Resolution",
                    "section": "resolution",
                    "target_words": 300,
                    "segment_goal": "Land the emotional close.",
                    "literal_required_windows": [{"start": 700.0, "end": 744.08}],
                    "bridge_required_markers": ["ending_bridge", "callback_line"],
                    "closure_mode": "reflective",
                }
            ]
        }

        result = compute_generation_params(params, beat_sheet)
        segment_plan = cast(list[JsonDict], getattr(result, "segment_plan"))

        self.assertEqual(
            segment_plan[0]["literal_required_windows"], [{"start": 700.0, "end": 744.08}]
        )
        self.assertEqual(
            segment_plan[0]["bridge_required_markers"], ["ending_bridge", "callback_line"]
        )
        self.assertEqual(segment_plan[0]["closure_mode"], "reflective")


if __name__ == "__main__":
    _ = unittest.main()
