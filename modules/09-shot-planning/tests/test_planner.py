from __future__ import annotations

import logging
import sys
import unittest
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

JsonDict = dict[str, object]

planner_module = import_module("lib.planner")
create_shot_plan = cast(
    Callable[[list[JsonDict], JsonDict, JsonDict, logging.Logger], JsonDict],
    getattr(planner_module, "create_shot_plan"),
)

_logger = logging.getLogger("test_planner")


class TestCreateShotPlan(unittest.TestCase):
    def test_route_a_then_fallback(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_001",
                "index": 0,
                "text": "main engine start",
                "shot_hint_keywords": ["main engine"],
            },
            {
                "id": "seg_002",
                "index": 1,
                "text": "Andy arrives at prison",
                "shot_hint_keywords": ["shawshank"],
            },
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": "seq_001",
                    "start_sec": 0.0,
                    "end_sec": 10.0,
                    "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 10.0}],
                    "dialogue_segments": [{"text": "we have main engine start"}],
                },
                {
                    "id": "seq_002",
                    "start_sec": 10.0,
                    "end_sec": 20.0,
                    "shots": [{"id": "shot_0002", "start_sec": 10.0, "end_sec": 20.0}],
                    "dialogue_segments": [{"text": "random unrelated subtitle"}],
                },
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {"min_confidence": 0.3, "coverage_threshold": 0.95, "max_reuse_penalty": 0.2},
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        first_shots = cast(list[JsonDict], assignments[0]["shots"])
        second_shots = cast(list[JsonDict], assignments[1]["shots"])
        self.assertEqual(len(assignments), 2)
        self.assertEqual(first_shots[0]["route"], "subtitle_anchor")
        self.assertEqual(second_shots[0]["route"], "fallback_timeline")

    def test_reuse_penalty_applies(self) -> None:
        script_segments: list[JsonDict] = [
            {"id": "seg_001", "index": 0, "text": "main engine", "shot_hint_keywords": ["engine"]},
            {"id": "seg_002", "index": 1, "text": "main engine", "shot_hint_keywords": ["engine"]},
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": "seq_001",
                    "start_sec": 0.0,
                    "end_sec": 15.0,
                    "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 15.0}],
                    "dialogue_segments": [{"text": "main engine nominal"}],
                }
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {"min_confidence": 0.3, "coverage_threshold": 0.95, "max_reuse_penalty": 0.2},
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        first_conf = cast(float, cast(list[JsonDict], assignments[0]["shots"])[0]["confidence"])
        second_conf = cast(float, cast(list[JsonDict], assignments[1]["shots"])[0]["confidence"])
        self.assertLess(float(second_conf), float(first_conf))

    def test_dialogue_summary_can_anchor_sequence(self) -> None:
        script_segments: list[JsonDict] = [
            {"id": "seg_001", "index": 0, "text": "dragon hunt", "shot_hint_keywords": ["dragon"]}
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": "seq_001",
                    "start_sec": 0.0,
                    "end_sec": 12.0,
                    "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 12.0}],
                    "dialogue_summary": "A dragon circles above the ridge.",
                    "dialogue_segments": [],
                }
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {"min_confidence": 0.3, "coverage_threshold": 0.95, "max_reuse_penalty": 0.2},
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        first_shot = cast(list[JsonDict], assignments[0]["shots"])[0]
        self.assertEqual(first_shot["route"], "subtitle_anchor")

    def test_time_range_keeps_opening_segment_in_early_window(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_001",
                "index": 0,
                "text": "dragon search begins",
                "shot_hint_keywords": ["dragon"],
                "time_range": {"start": 0.0, "end": 20.0},
            }
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": "seq_001",
                    "start_sec": 0.0,
                    "end_sec": 10.0,
                    "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 10.0}],
                    "dialogue_segments": [{"text": "the dragon is still far away"}],
                },
                {
                    "id": "seq_002",
                    "start_sec": 100.0,
                    "end_sec": 110.0,
                    "shots": [{"id": "shot_0002", "start_sec": 100.0, "end_sec": 110.0}],
                    "dialogue_segments": [{"text": "the dragon attacks now"}],
                },
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {"min_confidence": 0.3, "coverage_threshold": 0.95, "max_reuse_penalty": 0.2},
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        first_shot = cast(list[JsonDict], assignments[0]["shots"])[0]
        self.assertEqual(first_shot["shot_id"], "shot_0001")

    def test_beat_markers_create_non_fallback_route(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_001",
                "index": 0,
                "text": "silent chase across the ridge",
                "word_count": 150,
            },
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": "seq_001",
                    "start_sec": 0.0,
                    "end_sec": 20.0,
                    "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 20.0}],
                    "dialogue_segments": [],
                },
                {
                    "id": "seq_002",
                    "start_sec": 20.0,
                    "end_sec": 40.0,
                    "shots": [{"id": "shot_0002", "start_sec": 20.0, "end_sec": 40.0}],
                    "dialogue_segments": [],
                },
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {
                "min_confidence": 0.3,
                "coverage_threshold": 0.95,
                "max_reuse_penalty": 0.2,
                "beat_markers": [{"beat_type": "hook", "time_range": {"start": 0.0, "end": 40.0}}],
            },
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        shots = cast(list[JsonDict], assignments[0]["shots"])
        self.assertTrue(len(shots) >= 1)
        self.assertFalse(
            any(
                shot.get("route") == "fallback_timeline"
                and cast(dict[str, object], shot.get("match_details", {})).get("reason")
                == "hard_fallback_first_shot"
                for shot in shots
            )
        )

    def test_beat_markers_with_source_window_preserve_early_lead_in(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_001",
                "index": 0,
                "text": "dragon rescue setup",
                "shot_hint_keywords": ["dragon"],
                "word_count": 160,
                "time_range": {"start": 0.0, "end": 120.0},
            }
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": "seq_001",
                    "start_sec": 0.0,
                    "end_sec": 30.0,
                    "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 30.0}],
                    "dialogue_segments": [],
                },
                {
                    "id": "seq_002",
                    "start_sec": 30.0,
                    "end_sec": 50.0,
                    "shots": [{"id": "shot_0002", "start_sec": 30.0, "end_sec": 50.0}],
                    "dialogue_segments": [],
                },
                {
                    "id": "seq_003",
                    "start_sec": 100.0,
                    "end_sec": 112.0,
                    "shots": [{"id": "shot_0003", "start_sec": 100.0, "end_sec": 112.0}],
                    "dialogue_segments": [{"text": "dragon"}],
                },
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {
                "min_confidence": 0.3,
                "coverage_threshold": 0.95,
                "max_reuse_penalty": 0.2,
                "beat_markers": [{"beat_type": "hook", "time_range": {"start": 0.0, "end": 120.0}}],
            },
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        shots = cast(list[JsonDict], assignments[0]["shots"])
        selected_ids = [str(shot["shot_id"]) for shot in shots]
        self.assertIn("shot_0001", selected_ids)
        self.assertLess(selected_ids.index("shot_0001"), selected_ids.index("shot_0003"))

    def test_long_source_window_adds_tail_coverage(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_001",
                "index": 0,
                "text": "long pursuit reaches the ending reveal",
                "word_count": 150,
                "time_range": {"start": 0.0, "end": 300.0},
            }
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": f"seq_{idx + 1:03d}",
                    "start_sec": float(idx * 50),
                    "end_sec": float(idx * 50 + 20),
                    "shots": [
                        {
                            "id": f"shot_{idx + 1:04d}",
                            "start_sec": float(idx * 50),
                            "end_sec": float(idx * 50 + 20),
                        }
                    ],
                    "dialogue_segments": [],
                }
                for idx in range(6)
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {
                "min_confidence": 0.3,
                "coverage_threshold": 0.95,
                "max_reuse_penalty": 0.2,
                "beat_markers": [
                    {"beat_type": "close", "time_range": {"start": 0.0, "end": 300.0}}
                ],
            },
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        shots = cast(list[JsonDict], assignments[0]["shots"])
        self.assertGreaterEqual(max(cast(float, shot["out_point"]) for shot in shots), 210.0)
        self.assertLessEqual(cast(float, plan["max_source_gap_sec"]), 90.0)

    def test_narrow_beat_window_still_allows_gap_fill_to_segment_tail(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_001",
                "index": 0,
                "text": "travel continues into the ending",
                "word_count": 150,
                "time_range": {"start": 0.0, "end": 200.0},
            }
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": f"seq_{idx + 1:03d}",
                    "start_sec": float(idx * 40),
                    "end_sec": float(20 + idx * 40),
                    "shots": [
                        {
                            "id": f"shot_{idx + 1:04d}",
                            "start_sec": float(idx * 40),
                            "end_sec": float(20 + idx * 40),
                        }
                    ],
                    "dialogue_segments": [],
                }
                for idx in range(5)
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {
                "min_confidence": 0.3,
                "coverage_threshold": 0.95,
                "max_reuse_penalty": 0.2,
                "beat_markers": [
                    {"beat_type": "escalation", "time_range": {"start": 0.0, "end": 120.0}}
                ],
            },
            _logger,
        )

        self.assertLessEqual(cast(float, plan["max_source_gap_sec"]), 90.0)
        self.assertLessEqual(cast(float, plan["source_end_gap_sec"]), 90.0)

    def test_long_source_window_distribution_keeps_middle_checkpoint_shot(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_002",
                "index": 1,
                "text": "warmth breaks into attack and pursuit",
                "word_count": 120,
                "time_range": {"start": 0.0, "end": 120.0},
            }
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": f"seq_{idx + 1:03d}",
                    "start_sec": float(idx * 20),
                    "end_sec": float(idx * 20 + 10),
                    "shots": [
                        {
                            "id": f"shot_{idx + 1:04d}",
                            "start_sec": float(idx * 20),
                            "end_sec": float(idx * 20 + 10),
                        }
                    ],
                    "dialogue_segments": [],
                }
                for idx in range(6)
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {
                "min_confidence": 0.3,
                "coverage_threshold": 0.95,
                "max_reuse_penalty": 0.2,
                "beat_markers": [
                    {"beat_type": "escalation", "time_range": {"start": 0.0, "end": 120.0}}
                ],
            },
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        shots = cast(list[JsonDict], assignments[0]["shots"])
        selected_ids = [str(shot["shot_id"]) for shot in shots]
        self.assertIn("shot_0001", selected_ids)
        self.assertIn("shot_0004", selected_ids)
        self.assertIn("shot_0006", selected_ids)

    def test_resolution_segment_uses_tighter_gap_budget(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_004",
                "index": 3,
                "section": "resolution",
                "text": "final walk away lands at the end",
                "visual_intent": "Hold on grief and the final walk away.",
                "word_count": 120,
                "time_range": {"start": 600.0, "end": 744.08},
            }
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": f"seq_{idx + 1:03d}",
                    "start_sec": start,
                    "end_sec": start + 10.0,
                    "shots": [
                        {"id": f"shot_{idx + 1:04d}", "start_sec": start, "end_sec": start + 10.0}
                    ],
                    "dialogue_segments": [],
                }
                for idx, start in enumerate([600.0, 630.0, 690.0, 734.0])
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {
                "min_confidence": 0.3,
                "coverage_threshold": 0.95,
                "max_reuse_penalty": 0.2,
                "beat_markers": [
                    {"beat_type": "close", "time_range": {"start": 600.0, "end": 744.08}}
                ],
            },
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        shots = cast(list[JsonDict], assignments[0]["shots"])
        self.assertTrue(any(cast(float, shot["in_point"]) >= 690.0 for shot in shots))

    def test_sentence_alignment_keeps_earliest_bridge_anchor(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_001",
                "index": 0,
                "text": "Bridge forward. Then the late emblem appears.",
                "word_count": 120,
                "time_range": {"start": 0.0, "end": 120.0},
            }
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": "seq_001",
                    "start_sec": 0.0,
                    "end_sec": 20.0,
                    "summary": "Bridge forward into the next chapter.",
                    "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 20.0}],
                    "dialogue_segments": [],
                },
                {
                    "id": "seq_002",
                    "start_sec": 60.0,
                    "end_sec": 80.0,
                    "summary": "The late emblem appears at the center of the frame.",
                    "shots": [{"id": "shot_0002", "start_sec": 60.0, "end_sec": 80.0}],
                    "dialogue_segments": [],
                },
                {
                    "id": "seq_003",
                    "start_sec": 100.0,
                    "end_sec": 120.0,
                    "summary": "The final image closes the section.",
                    "shots": [{"id": "shot_0003", "start_sec": 100.0, "end_sec": 120.0}],
                    "dialogue_segments": [],
                },
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {
                "min_confidence": 0.3,
                "coverage_threshold": 0.95,
                "max_reuse_penalty": 0.2,
                "beat_markers": [
                    {"beat_type": "close", "time_range": {"start": 0.0, "end": 120.0}}
                ],
            },
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        shots = cast(list[JsonDict], assignments[0]["shots"])
        self.assertEqual(str(shots[0]["shot_id"]), "shot_0001")
        self.assertEqual(str(shots[-1]["shot_id"]), "shot_0003")

    def test_boundary_bridge_injection_adds_tail_candidate(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_004",
                "index": 3,
                "section": "resolution",
                "text": "final resolution moves toward the ending",
                "word_count": 120,
                "time_range": {"start": 600.0, "end": 744.08},
            }
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": "seq_001",
                    "start_sec": 600.0,
                    "end_sec": 610.0,
                    "summary": "Opening of the final section.",
                    "shots": [{"id": "shot_0001", "start_sec": 600.0, "end_sec": 610.0}],
                    "dialogue_segments": [],
                },
                {
                    "id": "seq_002",
                    "start_sec": 720.0,
                    "end_sec": 744.08,
                    "summary": "The final image closes the section.",
                    "shots": [{"id": "shot_0002", "start_sec": 720.0, "end_sec": 744.08}],
                    "dialogue_segments": [],
                },
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {
                "min_confidence": 0.3,
                "coverage_threshold": 0.95,
                "max_reuse_penalty": 0.2,
                "beat_markers": [
                    {"beat_type": "close", "time_range": {"start": 600.0, "end": 744.08}}
                ],
            },
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        shots = cast(list[JsonDict], assignments[0]["shots"])
        selected_ids = [str(shot["shot_id"]) for shot in shots]
        self.assertIn("shot_0002", selected_ids)

    def test_segment_with_beat_window_keeps_minimum_beat_candidate(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_002",
                "index": 1,
                "section": "development",
                "text": "The attack keeps building into the next movement.",
                "word_count": 80,
                "time_range": {"start": 120.0, "end": 330.0},
                "beat_markers": [
                    {"beat_type": "escalation", "time_range": {"start": 126.0, "end": 330.0}}
                ],
            }
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": "seq_001",
                    "start_sec": 200.0,
                    "end_sec": 210.0,
                    "shots": [{"id": "shot_0001", "start_sec": 200.0, "end_sec": 210.0}],
                    "dialogue_segments": [],
                }
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {
                "min_confidence": 0.3,
                "coverage_threshold": 0.95,
                "max_reuse_penalty": 0.2,
                "beat_markers": [
                    {"beat_type": "escalation", "time_range": {"start": 126.0, "end": 330.0}}
                ],
            },
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        shots = cast(list[JsonDict], assignments[0]["shots"])
        self.assertTrue(any(str(shot["route"]) == "beat_anchor" for shot in shots))

    def test_boundary_bridge_can_inherit_local_beat_path_from_global_marker(self) -> None:
        script_segments: list[JsonDict] = [
            {
                "id": "seg_001",
                "index": 0,
                "text": "The opening hook bridges into the chase.",
                "word_count": 80,
                "time_range": {"start": 0.0, "end": 120.0},
                "beat_marker_refs": ["hook"],
            }
        ]
        scene_index: JsonDict = {
            "sequences": [
                {
                    "id": "seq_001",
                    "start_sec": 0.0,
                    "end_sec": 20.0,
                    "summary": "Opening setup.",
                    "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 20.0}],
                    "dialogue_segments": [],
                },
                {
                    "id": "seq_002",
                    "start_sec": 100.0,
                    "end_sec": 120.0,
                    "summary": "Bridge into the next chapter.",
                    "shots": [{"id": "shot_0002", "start_sec": 100.0, "end_sec": 120.0}],
                    "dialogue_segments": [],
                },
            ]
        }

        plan = create_shot_plan(
            script_segments,
            scene_index,
            {
                "min_confidence": 0.3,
                "coverage_threshold": 0.95,
                "max_reuse_penalty": 0.2,
                "beat_markers": [
                    {"id": "hook", "beat_type": "hook", "time_range": {"start": 0.0, "end": 120.0}}
                ],
            },
            _logger,
        )

        assignments = cast(list[JsonDict], plan["assignments"])
        shots = cast(list[JsonDict], assignments[0]["shots"])
        self.assertTrue(
            any(
                cast(dict[str, object], shot.get("match_details", {})).get(
                    "inherited_beat_candidate"
                )
                is True
                for shot in shots
            )
        )


if __name__ == "__main__":
    _ = unittest.main()
