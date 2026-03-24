from __future__ import annotations

import sys
import re
import unittest
from importlib import import_module
from pathlib import Path
from typing import Callable, Protocol, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

qc = import_module("lib.qc")


class ConsistencyResultLike(Protocol):
    character_names: dict[str, int]
    duplicate_sentences: list[dict[str, object]]
    unsupported_entities_count: int
    total_words_deviation_pct: float
    all_segments_passed: bool


run_consistency_check = cast(Callable[..., ConsistencyResultLike], qc.run_consistency_check)


def _segment(
    text: str,
    *,
    hard_words: list[str] | None = None,
    pronunciation_notes: dict[str, str] | None = None,
) -> dict[str, object]:
    if re.search(r"[\u4e00-\u9fff\u3400-\u4dbf]", text):
        word_count = len(re.findall(r"[\u4e00-\u9fff\u3400-\u4dbf]", text))
    else:
        word_count = len(text.split())
    return {
        "text": text,
        "word_count": word_count,
        "quality_flags": {"passed": True, "cliche_count": 0, "retry_count": 0},
        "voiceability": {
            "max_sentence_words": 0,
            "hard_words": hard_words or [],
            "pronunciation_notes": pronunciation_notes or {},
        },
    }


class TestQc(unittest.TestCase):
    def test_duplicate_sentence_across_non_adjacent_segments_fails(self) -> None:
        repeated = "Clara steps into the frozen hall and hears the gears groan under the ice."
        segments = [
            _segment(repeated),
            _segment("The city trembles as old machines wake below the bridge at dawn."),
            _segment(repeated),
        ]

        result = run_consistency_check(
            segments, target_words=30, outline_text="Clara enters a frozen hall."
        )

        self.assertEqual(len(result.duplicate_sentences), 1)
        self.assertFalse(result.all_segments_passed)

    def test_unsupported_entity_is_counted(self) -> None:
        segments = [_segment("Clara follows Orion through the tower while the alarms pulse.")]

        result = run_consistency_check(
            segments,
            target_words=12,
            outline_text="Clara moves through the tower as alarms pulse in the walls.",
        )

        self.assertEqual(result.unsupported_entities_count, 1)
        self.assertFalse(result.all_segments_passed)

    def test_sentence_initial_phrase_is_not_treated_as_character_name(self) -> None:
        segments = [_segment("Once Scales crack in the dark while Captain Sol steadies the torch.")]

        result = run_consistency_check(
            segments,
            target_words=12,
            outline_text="Captain Sol enters the cavern with a torch.",
        )

        self.assertNotIn("Once Scales", result.character_names)
        self.assertEqual(result.character_names.get("Captain Sol"), 1)

    def test_sentence_initial_entity_is_counted_as_unsupported(self) -> None:
        segments = [_segment("Captain Mira orders Clara through the gate before sunrise.")]

        result = run_consistency_check(
            segments,
            target_words=12,
            outline_text="Clara slips through the gate before sunrise.",
        )

        self.assertEqual(result.unsupported_entities_count, 1)
        self.assertFalse(result.all_segments_passed)

    def test_zh_duplicate_sentence_is_detected(self) -> None:
        repeated = "赛莉亚走进实验室，发现警报已经响起。"
        segments = [
            _segment(repeated),
            _segment("汤姆站在桥上，看着火箭穿过夜空。"),
            _segment(repeated),
        ]

        result = run_consistency_check(
            segments,
            target_words=40,
            outline_text="赛莉亚走进实验室，发现警报已经响起。汤姆站在桥上，看着火箭穿过夜空。",
            language="zh",
        )

        self.assertEqual(len(result.duplicate_sentences), 1)
        self.assertFalse(result.all_segments_passed)

    def test_zh_unsupported_entity_is_counted_from_voiceability(self) -> None:
        segments = [
            _segment(
                "赛莉亚走进实验室，发现警报已经响起。",
                hard_words=["赛莉亚"],
                pronunciation_notes={"赛莉亚": "sai li ya"},
            )
        ]

        result = run_consistency_check(
            segments,
            target_words=20,
            outline_text="工程师走进实验室，发现警报已经响起。",
            language="zh",
        )

        self.assertEqual(result.unsupported_entities_count, 1)
        self.assertFalse(result.all_segments_passed)


if __name__ == "__main__":
    _ = unittest.main()
