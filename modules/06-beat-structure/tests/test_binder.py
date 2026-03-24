from __future__ import annotations

# Author: Jimi

import sys
import unittest
from importlib import import_module
from pathlib import Path
from typing import Callable, Protocol, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

binder = import_module("lib.binder")


class BindingResultLike(Protocol):
    valid_chapters: list[int]
    invalid_chapters: list[int]
    all_valid: bool
    coverage_pct: float


class ForeshadowResultLike(Protocol):
    complete_pairs: list[dict[str, object]]
    orphaned_foreshadows: list[str]
    all_complete: bool


validate_bindings = cast(Callable[..., BindingResultLike], binder.validate_bindings)
validate_foreshadow_pairs = cast(
    Callable[..., ForeshadowResultLike], binder.validate_foreshadow_pairs
)
remove_orphaned_foreshadows = cast(Callable[..., None], binder.remove_orphaned_foreshadows)
repair_bindings = cast(Callable[..., list[dict[str, object]]], binder.repair_bindings)
generate_fallback_beat_sheet = cast(
    Callable[..., dict[str, object]], binder.generate_fallback_beat_sheet
)
compress_durations = cast(Callable[..., None], binder.compress_durations)


class TestBinder(unittest.TestCase):
    def _build_sequences(self, total: int = 20, step: float = 10.0) -> list[dict[str, object]]:
        sequences: list[dict[str, object]] = []
        for index in range(total):
            seq_no = index + 1
            start_sec = index * step
            end_sec = (index + 1) * step
            sequences.append(
                {
                    "id": f"seq_{seq_no:03d}",
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                }
            )
        return sequences

    def _build_chapter(
        self,
        *,
        chapter_id: str,
        sequence_id_range: list[str] | None = None,
        time_range: dict[str, float] | None = None,
        chapter_tags: list[str] | None = None,
        duration: float = 50.0,
    ) -> dict[str, object]:
        return {
            "chapter_id": chapter_id,
            "sequence_id_range": sequence_id_range if sequence_id_range is not None else [],
            "time_range": time_range,
            "chapter_tags": chapter_tags if chapter_tags is not None else ["escalation"],
            "target_duration_sec": duration,
            "target_words": round(duration * 2.5),
            "foreshadow_payoff": None,
        }

    def _total_duration(self, chapters: list[dict[str, object]]) -> float:
        return sum(float(cast(float | int, chapter["target_duration_sec"])) for chapter in chapters)

    def test_valid_bindings_all_pass(self) -> None:
        chapters = [
            self._build_chapter(chapter_id="ch_001", sequence_id_range=["seq_001", "seq_002"]),
            self._build_chapter(chapter_id="ch_002", sequence_id_range=["seq_003", "seq_004"]),
            self._build_chapter(chapter_id="ch_003", sequence_id_range=["seq_005", "seq_006"]),
        ]
        sequence_ids = frozenset({"seq_001", "seq_002", "seq_003", "seq_004", "seq_005", "seq_006"})

        result = validate_bindings(
            chapters=chapters,
            sequence_ids=sequence_ids,
            total_duration_sec=120.0,
        )
        self.assertTrue(result.all_valid)
        self.assertEqual(result.invalid_chapters, [])

    def test_invalid_sequence_id(self) -> None:
        chapters = [
            self._build_chapter(chapter_id="ch_001", sequence_id_range=["seq_001"]),
            self._build_chapter(chapter_id="ch_002", sequence_id_range=["seq_999"]),
        ]
        sequence_ids = frozenset({"seq_001", "seq_002"})

        result = validate_bindings(
            chapters=chapters,
            sequence_ids=sequence_ids,
            total_duration_sec=120.0,
        )
        self.assertIn(1, result.invalid_chapters)
        self.assertFalse(result.all_valid)

    def test_valid_time_range_only(self) -> None:
        chapters = [
            self._build_chapter(
                chapter_id="ch_001",
                sequence_id_range=[],
                time_range={"start": 10.0, "end": 40.0},
            )
        ]

        result = validate_bindings(
            chapters=chapters,
            sequence_ids=frozenset({"seq_001"}),
            total_duration_sec=120.0,
        )
        self.assertTrue(result.all_valid)
        self.assertEqual(result.valid_chapters, [0])

    def test_no_binding_at_all(self) -> None:
        chapters = [self._build_chapter(chapter_id="ch_001", sequence_id_range=[], time_range=None)]

        result = validate_bindings(
            chapters=chapters,
            sequence_ids=frozenset({"seq_001"}),
            total_duration_sec=120.0,
        )
        self.assertFalse(result.all_valid)
        self.assertEqual(result.invalid_chapters, [0])

    def test_coverage_calculation(self) -> None:
        sequence_ids = frozenset({f"seq_{i:03d}" for i in range(1, 21)})
        chapters = [
            self._build_chapter(
                chapter_id="ch_001", sequence_id_range=[f"seq_{i:03d}" for i in range(1, 5)]
            ),
            self._build_chapter(
                chapter_id="ch_002", sequence_id_range=[f"seq_{i:03d}" for i in range(5, 9)]
            ),
            self._build_chapter(
                chapter_id="ch_003", sequence_id_range=[f"seq_{i:03d}" for i in range(9, 13)]
            ),
            self._build_chapter(
                chapter_id="ch_004", sequence_id_range=[f"seq_{i:03d}" for i in range(13, 17)]
            ),
            self._build_chapter(chapter_id="ch_005", sequence_id_range=["seq_017", "seq_018"]),
        ]

        result = validate_bindings(
            chapters=chapters,
            sequence_ids=sequence_ids,
            total_duration_sec=300.0,
        )
        self.assertAlmostEqual(result.coverage_pct, 90.0, places=6)

    def test_foreshadow_pairs_complete(self) -> None:
        chapters = [
            self._build_chapter(chapter_id="ch_001"),
            self._build_chapter(chapter_id="ch_002"),
        ]
        chapters[0]["foreshadow_payoff"] = {
            "pair_id": "fp_001",
            "type": "foreshadow",
            "description": "Gun is introduced",
        }
        chapters[1]["foreshadow_payoff"] = {
            "pair_id": "fp_001",
            "type": "payoff",
            "description": "Gun is fired",
        }

        result = validate_foreshadow_pairs(chapters=chapters)
        self.assertTrue(result.all_complete)
        self.assertEqual(len(result.complete_pairs), 1)

    def test_orphaned_foreshadow(self) -> None:
        chapters = [self._build_chapter(chapter_id="ch_001")]
        chapters[0]["foreshadow_payoff"] = {
            "pair_id": "fp_001",
            "type": "foreshadow",
            "description": "Only setup",
        }

        result = validate_foreshadow_pairs(chapters=chapters)
        self.assertFalse(result.all_complete)
        self.assertIn("fp_001", result.orphaned_foreshadows)

    def test_remove_orphaned_foreshadows(self) -> None:
        chapters = [self._build_chapter(chapter_id="ch_001")]
        chapters[0]["foreshadow_payoff"] = {
            "pair_id": "fp_001",
            "type": "foreshadow",
            "description": "Only setup",
        }

        remove_orphaned_foreshadows(chapters=chapters, orphaned_pair_ids=["fp_001"])
        self.assertIsNone(chapters[0]["foreshadow_payoff"])

    def test_repair_bindings_from_time_range(self) -> None:
        sequences = self._build_sequences(total=6, step=10.0)
        chapters = [
            self._build_chapter(
                chapter_id="ch_001",
                sequence_id_range=["seq_999"],
                time_range={"start": 10.0, "end": 50.0},
            )
        ]

        repaired = repair_bindings(
            chapters=chapters,
            sequences=sequences,
            total_duration_sec=40.0,
        )
        self.assertEqual(
            repaired[0]["sequence_id_range"], ["seq_002", "seq_003", "seq_004", "seq_005"]
        )

    def test_generate_fallback_beat_sheet(self) -> None:
        section_budgets: list[dict[str, object]] = [
            {"section_name": "hook", "target_duration_sec": 20.0},
            {"section_name": "setup", "target_duration_sec": 40.0},
            {"section_name": "closing", "target_duration_sec": 20.0},
        ]
        sequences = self._build_sequences(total=6, step=10.0)

        beat_sheet = generate_fallback_beat_sheet(
            section_budgets=section_budgets,
            sequences=sequences,
            words_per_sec=2.5,
            target_duration_sec=80.0,
        )

        chapters = cast(list[dict[str, object]], beat_sheet["chapters"])
        self.assertEqual(len(chapters), 3)
        self.assertEqual(chapters[0]["chapter_id"], "ch_001")
        self.assertTrue(all(len(str(ch["segment_goal"])) >= 15 for ch in chapters))

    def test_compress_durations(self) -> None:
        chapters = [
            self._build_chapter(chapter_id="ch_001", chapter_tags=["hook"], duration=60.0),
            self._build_chapter(chapter_id="ch_002", chapter_tags=["setup"], duration=200.0),
            self._build_chapter(chapter_id="ch_003", chapter_tags=["escalation"], duration=220.0),
        ]
        before_total = self._total_duration(chapters)
        before_diff = abs(before_total - 300.0)

        compress_durations(
            chapters=chapters,
            target_duration_sec=300.0,
            words_per_sec=2.5,
            compressible_sections=frozenset({"setup", "escalation"}),
            protected_sections=frozenset({"hook"}),
        )

        after_total = self._total_duration(chapters)
        after_diff = abs(after_total - 300.0)
        self.assertLess(after_diff, before_diff)


if __name__ == "__main__":
    _ = unittest.main()
