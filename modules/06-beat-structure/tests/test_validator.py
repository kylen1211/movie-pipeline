from __future__ import annotations

# Author: Jimi

import sys
import unittest
from importlib import import_module
from pathlib import Path
from typing import Callable, Protocol, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

recipes = import_module("lib.recipes")
validator = import_module("lib.validator")


class SectionDefLike(Protocol):
    section_name: str
    ratio: float


class RecipeLike(Protocol):
    recipe_id: str
    sections: tuple[SectionDefLike, ...]


class RuleCheckLike(Protocol):
    passed: bool


class ValidateResultLike(Protocol):
    rule_checks: dict[str, RuleCheckLike]
    overall_passed: bool
    needs_review: bool
    warnings: list[str]
    auto_corrections: int


RECIPES = cast(dict[str, RecipeLike], recipes.RECIPES)
get_valid_sections = cast(Callable[..., frozenset[str]], recipes.get_valid_sections)
validate_beat_sheet = cast(Callable[..., ValidateResultLike], validator.validate_beat_sheet)


class TestValidator(unittest.TestCase):
    def _build_valid_chapter(
        self,
        *,
        chapter_id: str,
        chapter_label: str,
        section: str,
        target_duration_sec: float,
        target_words: int,
    ) -> dict[str, object]:
        return {
            "chapter_id": chapter_id,
            "chapter_label": chapter_label,
            "section": section,
            "target_duration_sec": target_duration_sec,
            "target_words": target_words,
            "segment_goal": f"{chapter_label} builds clear momentum.",
            "beat_marker_refs": ["escalation"],
            "chapter_tags": [section],
            "emotion_arc": "tension",
            "foreshadow_payoff": None,
        }

    def _build_valid_data(self) -> dict[str, object]:
        chapters: list[dict[str, object]] = [
            self._build_valid_chapter(
                chapter_id="ch_001",
                chapter_label="Hook",
                section="hook",
                target_duration_sec=21.0,
                target_words=52,
            ),
            self._build_valid_chapter(
                chapter_id="ch_002",
                chapter_label="Setup",
                section="setup",
                target_duration_sec=63.0,
                target_words=158,
            ),
            self._build_valid_chapter(
                chapter_id="ch_003",
                chapter_label="Escalation",
                section="escalation",
                target_duration_sec=231.0,
                target_words=578,
            ),
            self._build_valid_chapter(
                chapter_id="ch_004",
                chapter_label="Reveal",
                section="reveal",
                target_duration_sec=63.0,
                target_words=158,
            ),
            self._build_valid_chapter(
                chapter_id="ch_005",
                chapter_label="Closing",
                section="closing",
                target_duration_sec=42.0,
                target_words=105,
            ),
        ]
        chapters[0]["beat_marker_refs"] = ["hook"]
        chapters[-1]["beat_marker_refs"] = ["close"]
        chapters[-1]["emotion_arc"] = "calm"
        return {"chapters": chapters}

    def _build_chapters(self, data: dict[str, object]) -> list[dict[str, object]]:
        return cast(list[dict[str, object]], data["chapters"])

    def _validate(
        self, data: dict[str, object], target_duration_sec: float = 420.0
    ) -> ValidateResultLike:
        recipe = RECIPES["five_act_action"]
        valid_sections = get_valid_sections(recipe=recipe)
        return validate_beat_sheet(
            data=data,
            valid_sections=valid_sections,
            words_per_sec=2.5,
            target_duration_sec=target_duration_sec,
        )

    def test_valid_beat_sheet_passes(self) -> None:
        data = self._build_valid_data()
        result = self._validate(data)

        self.assertTrue(result.overall_passed)
        self.assertFalse(result.needs_review)
        self.assertTrue(all(check.passed for check in result.rule_checks.values()))
        self.assertEqual(result.warnings, [])

    def test_missing_field_fails(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        del chapters[0]["chapter_label"]

        result = self._validate(data)
        self.assertFalse(result.rule_checks["field_completeness"].passed)

    def test_chapter_count_too_few(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        data["chapters"] = chapters[:2]

        result = self._validate(data)
        self.assertFalse(result.rule_checks["chapter_count"].passed)

    def test_chapter_count_too_many(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        template = chapters[0]
        extra_chapters: list[dict[str, object]] = []
        for idx in range(4):
            extra = dict(template)
            extra["chapter_id"] = f"ch_10{idx}"
            extra["chapter_label"] = f"Extra {idx}"
            extra_chapters.append(extra)
        data["chapters"] = chapters + extra_chapters

        result = self._validate(data)
        self.assertEqual(len(self._build_chapters(data)), 9)
        self.assertFalse(result.rule_checks["chapter_count"].passed)

    def test_duration_deviation_over_20pct(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        for chapter in chapters:
            chapter["target_duration_sec"] = 120.0
            chapter["target_words"] = 300

        result = self._validate(data, target_duration_sec=420.0)
        self.assertFalse(result.rule_checks["duration_deviation"].passed)

    def test_segment_goal_too_short(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        chapters[1]["segment_goal"] = "too short!"

        result = self._validate(data)
        self.assertFalse(result.rule_checks["segment_goal_length"].passed)

    def test_invalid_section_enum(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        chapters[1]["section"] = "invalid"

        result = self._validate(data)
        self.assertFalse(result.rule_checks["section_enum"].passed)

    def test_invalid_emotion_arc(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        chapters[2]["emotion_arc"] = "rage"

        result = self._validate(data)
        self.assertFalse(result.rule_checks["emotion_arc_enum"].passed)

    def test_empty_chapter_tags(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        chapters[2]["chapter_tags"] = []

        result = self._validate(data)
        self.assertFalse(result.rule_checks["chapter_tags_nonempty"].passed)

    def test_invalid_beat_marker_ref(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        chapters[2]["beat_marker_refs"] = ["invalid"]

        result = self._validate(data)
        self.assertFalse(result.rule_checks["beat_marker_refs_enum"].passed)

    def test_duplicate_chapter_id(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        chapters[1]["chapter_id"] = chapters[0]["chapter_id"]

        result = self._validate(data)
        self.assertFalse(result.rule_checks["chapter_id_uniqueness"].passed)

    def test_invalid_pair_id_format(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        chapters[0]["foreshadow_payoff"] = {
            "pair_id": "bad",
            "type": "foreshadow",
            "description": "Invalid pair id format",
        }

        result = self._validate(data)
        self.assertFalse(result.rule_checks["pair_id_format"].passed)

    def test_target_words_auto_correction(self) -> None:
        data = self._build_valid_data()
        chapters = self._build_chapters(data)
        chapters[3]["target_words"] = 1

        result = self._validate(data)
        self.assertEqual(chapters[3]["target_words"], 158)
        self.assertEqual(result.auto_corrections, 1)

    def test_computed_fields_written(self) -> None:
        data = self._build_valid_data()
        _ = self._validate(data)

        self.assertEqual(data["actual_duration_sec"], 420.0)
        self.assertEqual(data["duration_deviation_pct"], 0.0)
        self.assertEqual(data["total_words"], 1051)
        self.assertEqual(data["total_chapters"], 5)


if __name__ == "__main__":
    _ = unittest.main()
