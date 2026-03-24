from __future__ import annotations

import importlib
import importlib.util
import sys
import unittest
from pathlib import Path
from typing import Callable, cast

MODULE_ROOT = Path(__file__).resolve().parent.parent

JsonDict = dict[str, object]

spec = importlib.util.spec_from_file_location("render_qc", MODULE_ROOT / "lib" / "qc.py")
if spec is None or spec.loader is None:
    raise ImportError("Cannot load render qc module")
_qc = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = _qc
spec.loader.exec_module(_qc)

check_ending_coverage = cast(Callable[[JsonDict], JsonDict], getattr(_qc, "_check_ending_coverage"))
check_semantic_evidence = cast(
    Callable[[JsonDict], JsonDict], getattr(_qc, "_check_semantic_evidence")
)


class TestEndingCoverage(unittest.TestCase):
    def test_passes_when_gaps_are_small(self) -> None:
        edl_data: JsonDict = {
            "validation": {
                "trailing_source_gap_sec": 12.0,
                "max_source_gap_sec": 20.0,
                "source_end_sec": 876.0,
            }
        }

        result = check_ending_coverage(edl_data)

        self.assertTrue(cast(bool, result["passed"]))

    def test_fails_when_trailing_gap_is_large(self) -> None:
        edl_data: JsonDict = {
            "validation": {
                "trailing_source_gap_sec": 240.179,
                "max_source_gap_sec": 240.179,
                "source_end_sec": 647.853,
            }
        }

        result = check_ending_coverage(edl_data)

        self.assertFalse(cast(bool, result["passed"]))
        self.assertIn("trailing_source_gap_sec", cast(str, result["detail"]))

    def test_passes_when_only_internal_gap_is_large(self) -> None:
        edl_data: JsonDict = {
            "validation": {
                "trailing_source_gap_sec": 15.004,
                "max_source_gap_sec": 133.841,
                "source_end_sec": 729.076,
                "effective_total_duration_sec": 744.08,
            }
        }

        result = check_ending_coverage(edl_data)

        self.assertTrue(cast(bool, result["passed"]))
        self.assertEqual(cast(float, result["max_source_gap_sec"]), 133.841)


class TestSemanticEvidence(unittest.TestCase):
    def test_warns_when_leading_or_trailing_gap_is_large(self) -> None:
        edl_data: JsonDict = {
            "validation": {
                "leading_source_gap_sec": 25.0,
                "trailing_source_gap_sec": 21.0,
            },
            "chapters": [{"avg_shot_duration_sec": 4.0}],
        }

        result = check_semantic_evidence(edl_data)

        self.assertTrue(cast(bool, result["warn"]))
        self.assertEqual(cast(int, result["evidence_count"]), 2)

    def test_passes_when_no_semantic_warning_evidence(self) -> None:
        edl_data: JsonDict = {
            "validation": {
                "leading_source_gap_sec": 10.0,
                "trailing_source_gap_sec": 12.0,
            },
            "chapters": [{"avg_shot_duration_sec": 4.0}],
        }

        result = check_semantic_evidence(edl_data)

        self.assertFalse(cast(bool, result["warn"]))
