from __future__ import annotations

import sys
import unittest
from importlib import import_module
from pathlib import Path
from typing import Callable, Protocol, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

JsonDict = dict[str, object]


class _ShotCandidateProto(Protocol):
    shot_id: str
    route: str
    fallback_type: str | None
    confidence: float


fallback_module = import_module("lib.fallback")
distribute_by_timeline = cast(
    Callable[[int, int, list[JsonDict], float], list[_ShotCandidateProto]],
    getattr(fallback_module, "distribute_by_timeline"),
)


class TestDistributeByTimeline(unittest.TestCase):
    def test_window_overlap_selection(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_001",
                "shots": [
                    {"id": "shot_0001", "start_sec": 0.0, "end_sec": 10.0},
                    {"id": "shot_0002", "start_sec": 10.0, "end_sec": 20.0},
                ],
            },
            {
                "id": "seq_002",
                "shots": [{"id": "shot_0003", "start_sec": 20.0, "end_sec": 30.0}],
            },
        ]

        candidates = distribute_by_timeline(1, 3, sequences, 30.0)

        shot_ids = [item.shot_id for item in candidates]
        self.assertIn("shot_0002", shot_ids)
        self.assertEqual(candidates[0].route, "fallback_timeline")
        self.assertEqual(candidates[0].fallback_type, "timeline_uniform")
        self.assertEqual(candidates[0].confidence, 0.1)

    def test_no_overlap_choose_nearest(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_001",
                "shots": [
                    {"id": "shot_0001", "start_sec": 0.0, "end_sec": 5.0},
                    {"id": "shot_0002", "start_sec": 40.0, "end_sec": 50.0},
                ],
            }
        ]

        candidates = distribute_by_timeline(1, 4, sequences, 20.0)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].shot_id, "shot_0001")


if __name__ == "__main__":
    _ = unittest.main()
