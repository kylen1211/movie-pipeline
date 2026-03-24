from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

run = import_module("run")
resolve_max_reading_speed_cps = cast(
    Callable[..., float], getattr(run, "_resolve_max_reading_speed_cps")
)


def test_content_profile_caps_manifest_reading_speed_limit() -> None:
    result = resolve_max_reading_speed_cps(
        params={"max_reading_speed_cps": 20.0},
        content_profile={"parameters": {"max_subtitle_cps": 15}},
        default_limit=20.0,
    )

    assert result == 15.0


def test_manifest_keeps_stricter_limit_than_content_profile() -> None:
    result = resolve_max_reading_speed_cps(
        params={"max_reading_speed_cps": 12.0},
        content_profile={"parameters": {"max_subtitle_cps": 15}},
        default_limit=20.0,
    )

    assert result == 12.0
