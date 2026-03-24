from __future__ import annotations

# Author: Jimi

import sys
import unittest
from importlib import import_module
from pathlib import Path
from typing import Callable, Protocol, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

recipes = import_module("lib.recipes")


class SectionDefLike(Protocol):
    section_name: str
    ratio: float


class RecipeLike(Protocol):
    recipe_id: str
    sections: tuple[SectionDefLike, ...]


RECIPES = cast(dict[str, RecipeLike], recipes.RECIPES)
TEMPLATE_ID_TO_RECIPE = cast(dict[str, str], recipes.TEMPLATE_ID_TO_RECIPE)
get_recipe = cast(Callable[..., tuple[RecipeLike, bool]], recipes.get_recipe)
compute_section_budgets = cast(
    Callable[..., list[dict[str, object]]], recipes.compute_section_budgets
)
get_valid_sections = cast(Callable[..., frozenset[str]], recipes.get_valid_sections)


class TestRecipes(unittest.TestCase):
    def test_get_recipe_known_template(self) -> None:
        for template_id, recipe_id in TEMPLATE_ID_TO_RECIPE.items():
            recipe, needs_review = get_recipe(template_id=template_id)
            self.assertEqual(recipe.recipe_id, recipe_id)
            self.assertFalse(needs_review)

    def test_get_recipe_unknown_template(self) -> None:
        recipe, needs_review = get_recipe(template_id="unknown_template")
        self.assertEqual(recipe.recipe_id, "five_act_action")
        self.assertTrue(needs_review)

    def test_recipe_ratios_sum_to_one(self) -> None:
        for recipe in RECIPES.values():
            ratio_sum = sum(section.ratio for section in recipe.sections)
            self.assertAlmostEqual(ratio_sum, 1.0, places=9)

    def test_compute_section_budgets_five_act(self) -> None:
        recipe = RECIPES["five_act_action"]
        budgets = compute_section_budgets(
            recipe=recipe,
            target_duration_sec=420,
            words_per_sec=2.5,
        )
        by_section = {cast(str, item["section_name"]): item for item in budgets}

        self.assertAlmostEqual(
            cast(float, by_section["hook"]["target_duration_sec"]), 21.0, places=9
        )
        self.assertEqual(by_section["hook"]["target_words"], 52)
        self.assertAlmostEqual(
            cast(float, by_section["setup"]["target_duration_sec"]), 63.0, places=9
        )
        self.assertEqual(by_section["setup"]["target_words"], 158)
        self.assertAlmostEqual(
            cast(float, by_section["escalation"]["target_duration_sec"]), 231.0, places=9
        )
        self.assertEqual(by_section["escalation"]["target_words"], 578)
        self.assertAlmostEqual(
            cast(float, by_section["reveal"]["target_duration_sec"]), 63.0, places=9
        )
        self.assertEqual(by_section["reveal"]["target_words"], 158)
        self.assertAlmostEqual(
            cast(float, by_section["closing"]["target_duration_sec"]), 42.0, places=9
        )
        self.assertEqual(by_section["closing"]["target_words"], 105)

    def test_compute_section_budgets_three_act(self) -> None:
        recipe = RECIPES["three_act_drama"]
        budgets = compute_section_budgets(
            recipe=recipe,
            target_duration_sec=420,
            words_per_sec=2.5,
        )
        by_section = {cast(str, item["section_name"]): item for item in budgets}

        self.assertAlmostEqual(
            cast(float, by_section["setup"]["target_duration_sec"]), 84.0, places=9
        )
        self.assertEqual(by_section["setup"]["target_words"], 210)
        self.assertAlmostEqual(
            cast(float, by_section["confrontation"]["target_duration_sec"]), 252.0, places=9
        )
        self.assertEqual(by_section["confrontation"]["target_words"], 630)
        self.assertAlmostEqual(
            cast(float, by_section["resolution"]["target_duration_sec"]), 84.0, places=9
        )
        self.assertEqual(by_section["resolution"]["target_words"], 210)

    def test_get_valid_sections(self) -> None:
        for recipe in RECIPES.values():
            expected = frozenset(section.section_name for section in recipe.sections)
            self.assertEqual(get_valid_sections(recipe=recipe), expected)

    def test_all_template_ids_mapped(self) -> None:
        expected_template_ids = {
            "thrill_replay",
            "countdown",
            "survival_route",
            "mission_procedure",
            "system_chain",
            "villain_game",
            "cost_ledger",
            "moral_choice",
            "ensemble_stress",
            "character_arc",
            "cynical_roast",
            "rules_explainer",
        }
        self.assertEqual(set(TEMPLATE_ID_TO_RECIPE.keys()), expected_template_ids)
        self.assertEqual(len(TEMPLATE_ID_TO_RECIPE), 12)


if __name__ == "__main__":
    _ = unittest.main()
