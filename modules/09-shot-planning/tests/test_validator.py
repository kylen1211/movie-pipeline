from __future__ import annotations

import sys
import unittest
import importlib.util
from pathlib import Path
from typing import Callable, cast

MODULE_ROOT = Path(__file__).resolve().parent.parent

JsonDict = dict[str, object]

spec = importlib.util.spec_from_file_location(
    "shot_plan_validator", MODULE_ROOT / "lib" / "validator.py"
)
if spec is None or spec.loader is None:
    raise ImportError("Cannot load shot planning validator module")
validator_module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = validator_module
spec.loader.exec_module(validator_module)
validate_plan = cast(
    Callable[[JsonDict, float, float], tuple[JsonDict, bool]],
    getattr(validator_module, "validate_plan"),
)


class TestValidatePlan(unittest.TestCase):
    def test_metrics_and_degraded_flag(self) -> None:
        plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "seg_001",
                    "coverage": True,
                    "shots": [
                        {
                            "shot_id": "shot_0001",
                            "confidence": 0.8,
                            "route": "subtitle_anchor",
                        },
                        {
                            "shot_id": "shot_0002",
                            "confidence": 0.1,
                            "route": "fallback_timeline",
                        },
                    ],
                },
                {
                    "segment_id": "seg_002",
                    "coverage": True,
                    "shots": [
                        {
                            "shot_id": "shot_0001",
                            "confidence": 0.6,
                            "route": "subtitle_anchor",
                        }
                    ],
                },
                {
                    "segment_id": "seg_003",
                    "coverage": False,
                    "shots": [],
                },
            ]
        }

        metrics, degraded = validate_plan(plan, 80.0, 0.0)
        self.assertEqual(metrics["coverage_pct"], 66.667)
        self.assertEqual(metrics["total_shots_assigned"], 3)
        route_breakdown = cast(JsonDict, metrics["route_breakdown"])
        self.assertEqual(route_breakdown["subtitle_anchor"], 2)
        self.assertEqual(route_breakdown["fallback_timeline"], 1)
        self.assertEqual(metrics["reuse_count"], 1)
        self.assertTrue(degraded)

    def test_beat_anchor_route_is_counted_separately(self) -> None:
        plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "seg_001",
                    "coverage": True,
                    "shots": [
                        {"shot_id": "shot_0001", "confidence": 0.35, "route": "beat_anchor"},
                        {"shot_id": "shot_0002", "confidence": 0.35, "route": "beat_anchor"},
                    ],
                }
            ]
        }

        metrics, degraded = validate_plan(plan, 80.0, 0.0)
        route_breakdown = cast(JsonDict, metrics["route_breakdown"])
        self.assertEqual(route_breakdown.get("fallback_timeline"), 0)
        self.assertEqual(route_breakdown.get("beat_anchor"), 2)
        self.assertEqual(metrics["key_beat_candidate_segments"], 1)
        self.assertEqual(metrics["key_beat_candidate_coverage_pct"], 100.0)

    def test_inherited_beat_candidate_pair_counts_as_usable_supply(self) -> None:
        plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "seg_001",
                    "coverage": True,
                    "shots": [
                        {
                            "shot_id": "shot_0001",
                            "confidence": 0.6,
                            "route": "subtitle_anchor",
                            "out_point": 1.0,
                            "in_point": 0.0,
                            "match_details": {
                                "inherited_beat_candidate": True,
                                "bridge_candidate": True,
                                "bridge_boundary": "head",
                            },
                        },
                        {
                            "shot_id": "shot_0002",
                            "confidence": 0.6,
                            "route": "subtitle_anchor",
                            "out_point": 2.2,
                            "in_point": 1.0,
                            "match_details": {
                                "inherited_beat_candidate": True,
                                "bridge_candidate": True,
                                "bridge_boundary": "tail",
                            },
                        },
                    ],
                }
            ]
        }

        metrics, _degraded = validate_plan(plan, 80.0, 0.0)

        self.assertEqual(metrics["key_beat_candidate_segments"], 1)
        self.assertEqual(metrics["fallback_pct"], 0.0)
        self.assertFalse(_degraded)

    def test_bridge_and_literal_candidate_metrics(self) -> None:
        plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "seg_001",
                    "coverage": True,
                    "shots": [
                        {
                            "shot_id": "shot_0001",
                            "confidence": 0.6,
                            "route": "subtitle_anchor",
                            "match_details": {"bridge_candidate": True, "bridge_boundary": "tail"},
                        }
                    ],
                },
                {
                    "segment_id": "seg_002",
                    "coverage": True,
                    "shots": [
                        {
                            "shot_id": "shot_0002",
                            "confidence": 0.35,
                            "route": "beat_anchor",
                            "match_details": {"beat_type": "close"},
                        }
                    ],
                },
            ]
        }

        metrics, _degraded = validate_plan(plan, 80.0, 0.0)

        self.assertEqual(metrics["bridge_candidate_count"], 1)
        self.assertEqual(metrics["bridge_candidate_density"], 0.5)
        self.assertEqual(metrics["literal_candidate_segments"], 1)
        self.assertEqual(metrics["literal_candidate_coverage_pct"], 50.0)

    def test_inherited_beat_candidate_counts_as_segment_beat_path(self) -> None:
        plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "seg_001",
                    "coverage": True,
                    "shots": [
                        {
                            "shot_id": "shot_0001",
                            "confidence": 0.6,
                            "route": "subtitle_anchor",
                            "out_point": 4.0,
                            "in_point": 0.0,
                            "match_details": {
                                "bridge_candidate": True,
                                "bridge_boundary": "head",
                                "inherited_beat_candidate": True,
                            },
                        }
                    ],
                }
            ]
        }

        metrics, _degraded = validate_plan(plan, 80.0, 0.0)

        self.assertEqual(metrics["key_beat_candidate_segments"], 1)
        self.assertEqual(metrics["key_beat_candidate_coverage_pct"], 100.0)

    def test_large_end_gap_marks_plan_degraded(self) -> None:
        plan: JsonDict = {
            "assignments": [
                {
                    "segment_id": "seg_001",
                    "coverage": True,
                    "shots": [
                        {
                            "shot_id": "shot_0001",
                            "confidence": 0.8,
                            "route": "subtitle_anchor",
                            "in_point": 0.0,
                            "out_point": 50.0,
                        }
                    ],
                }
            ]
        }

        metrics, degraded = validate_plan(plan, 80.0, 300.0)

        self.assertEqual(metrics["source_end_gap_sec"], 250.0)
        self.assertEqual(metrics["max_source_gap_sec"], 250.0)
        self.assertTrue(degraded)


if __name__ == "__main__":
    _ = unittest.main()
