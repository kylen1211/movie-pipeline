from __future__ import annotations

# Author: Jimi

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, Protocol, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

templates = import_module("lib.templates")


class TemplateLike(Protocol):
    template_id: str
    allowed_hook_type: list[str]
    allowed_tension_source: list[str]
    allowed_climax_positioning: list[str]
    allowed_closing_callback: list[str]
    default_hook_type: str
    default_tension_source: str
    default_climax_positioning: str
    default_closing_callback: str


TEMPLATES = cast(dict[str, TemplateLike], templates.TEMPLATES)
VALID_CLOSING_CALLBACKS = cast(frozenset[str], templates.VALID_CLOSING_CALLBACKS)
VALID_CLIMAX_POSITIONINGS = cast(frozenset[str], templates.VALID_CLIMAX_POSITIONINGS)
VALID_HOOK_TYPES = cast(frozenset[str], templates.VALID_HOOK_TYPES)
VALID_TENSION_SOURCES = cast(frozenset[str], templates.VALID_TENSION_SOURCES)
get_template = cast(Callable[[str], TemplateLike | None], templates.get_template)


def test_get_template_valid() -> None:
    template = get_template("cost_ledger")

    assert template is not None
    assert template.__class__.__name__ == "NarrativeTemplate"
    assert template.template_id == "cost_ledger"
    assert template.default_hook_type == "provocative_question"
    assert template.default_tension_source == "cumulative_cost"
    assert template.default_climax_positioning == "final_sacrifice"
    assert template.default_closing_callback == "cost_tally"


def test_get_template_invalid() -> None:
    assert get_template("nonexistent") is None


def test_all_templates_have_valid_enums() -> None:
    for template in TEMPLATES.values():
        assert set(template.allowed_hook_type).issubset(VALID_HOOK_TYPES)
        assert set(template.allowed_tension_source).issubset(VALID_TENSION_SOURCES)
        assert set(template.allowed_climax_positioning).issubset(VALID_CLIMAX_POSITIONINGS)
        assert set(template.allowed_closing_callback).issubset(VALID_CLOSING_CALLBACKS)


def test_template_defaults_in_allowed() -> None:
    for template in TEMPLATES.values():
        assert template.default_hook_type in template.allowed_hook_type
        assert template.default_tension_source in template.allowed_tension_source
        assert template.default_climax_positioning in template.allowed_climax_positioning
        assert template.default_closing_callback in template.allowed_closing_callback


def test_template_count() -> None:
    assert len(TEMPLATES) == 12
