from __future__ import annotations

# Author: Jimi

from dataclasses import dataclass

JsonDict = dict[str, object]

VALID_BEAT_MARKER_TYPES = frozenset({"hook", "escalation", "climax", "reveal", "payoff", "close"})
VALID_EMOTION_ARCS = frozenset({"tension", "humor", "sadness", "calm", "climax", "awe"})
VALID_RECIPE_IDS = frozenset({"five_act_action", "three_act_drama", "mystery_reveal"})


@dataclass(frozen=True, slots=True)
class SectionDef:
    section_name: str
    ratio: float
    allowed_emotion_arcs: frozenset[str]


@dataclass(frozen=True, slots=True)
class StructureRecipe:
    recipe_id: str
    recipe_name: str
    recipe_description: str
    sections: tuple[SectionDef, ...]


RECIPES: dict[str, StructureRecipe] = {
    "five_act_action": StructureRecipe(
        recipe_id="five_act_action",
        recipe_name="Five-Act Action",
        recipe_description=(
            "适用: thrill_replay, countdown, survival_route, mission_procedure, system_chain, "
            "villain_game"
        ),
        sections=(
            SectionDef(
                section_name="hook",
                ratio=0.05,
                allowed_emotion_arcs=frozenset({"tension", "climax"}),
            ),
            SectionDef(
                section_name="setup",
                ratio=0.15,
                allowed_emotion_arcs=frozenset({"tension", "calm"}),
            ),
            SectionDef(
                section_name="escalation",
                ratio=0.55,
                allowed_emotion_arcs=frozenset({"tension", "climax", "sadness", "awe"}),
            ),
            SectionDef(
                section_name="reveal",
                ratio=0.15,
                allowed_emotion_arcs=frozenset({"climax", "tension", "awe"}),
            ),
            SectionDef(
                section_name="closing",
                ratio=0.10,
                allowed_emotion_arcs=frozenset({"calm", "sadness", "awe"}),
            ),
        ),
    ),
    "three_act_drama": StructureRecipe(
        recipe_id="three_act_drama",
        recipe_name="Three-Act Drama",
        recipe_description="适用: cost_ledger, moral_choice, ensemble_stress, character_arc, cynical_roast",
        sections=(
            SectionDef(
                section_name="setup",
                ratio=0.20,
                allowed_emotion_arcs=frozenset({"calm", "tension"}),
            ),
            SectionDef(
                section_name="confrontation",
                ratio=0.60,
                allowed_emotion_arcs=frozenset({"tension", "climax", "sadness", "humor"}),
            ),
            SectionDef(
                section_name="resolution",
                ratio=0.20,
                allowed_emotion_arcs=frozenset({"calm", "sadness", "awe"}),
            ),
        ),
    ),
    "mystery_reveal": StructureRecipe(
        recipe_id="mystery_reveal",
        recipe_name="Mystery Reveal",
        recipe_description="适用: rules_explainer",
        sections=(
            SectionDef(
                section_name="hook", ratio=0.10, allowed_emotion_arcs=frozenset({"tension", "awe"})
            ),
            SectionDef(
                section_name="clues",
                ratio=0.40,
                allowed_emotion_arcs=frozenset({"tension", "calm"}),
            ),
            SectionDef(
                section_name="misdirection",
                ratio=0.20,
                allowed_emotion_arcs=frozenset({"tension", "humor"}),
            ),
            SectionDef(
                section_name="reveal", ratio=0.20, allowed_emotion_arcs=frozenset({"climax", "awe"})
            ),
            SectionDef(
                section_name="aftermath",
                ratio=0.10,
                allowed_emotion_arcs=frozenset({"calm", "sadness"}),
            ),
        ),
    ),
}

TEMPLATE_ID_TO_RECIPE: dict[str, str] = {
    "thrill_replay": "five_act_action",
    "countdown": "five_act_action",
    "survival_route": "five_act_action",
    "mission_procedure": "five_act_action",
    "system_chain": "five_act_action",
    "villain_game": "five_act_action",
    "cost_ledger": "three_act_drama",
    "moral_choice": "three_act_drama",
    "ensemble_stress": "three_act_drama",
    "character_arc": "three_act_drama",
    "cynical_roast": "three_act_drama",
    "rules_explainer": "mystery_reveal",
}

DEFAULT_RECIPE_ID = "five_act_action"


def get_recipe(*, template_id: str) -> tuple[StructureRecipe, bool]:
    recipe_id = TEMPLATE_ID_TO_RECIPE.get(template_id, DEFAULT_RECIPE_ID)
    needs_review = template_id not in TEMPLATE_ID_TO_RECIPE
    return RECIPES[recipe_id], needs_review


def compute_section_budgets(
    *, recipe: StructureRecipe, target_duration_sec: float, words_per_sec: float
) -> list[JsonDict]:
    budgets: list[JsonDict] = []
    for section in recipe.sections:
        section_duration = target_duration_sec * section.ratio
        budgets.append(
            {
                "section_name": section.section_name,
                "target_duration_sec": section_duration,
                "target_words": round(section_duration * words_per_sec),
                "ratio": section.ratio,
                "allowed_emotion_arcs": sorted(section.allowed_emotion_arcs),
            }
        )
    return budgets


def get_valid_sections(*, recipe: StructureRecipe) -> frozenset[str]:
    return frozenset(section.section_name for section in recipe.sections)
