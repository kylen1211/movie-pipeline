from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

run_module = importlib.import_module("run")
apply_words_per_sec = cast(
    Callable[..., float], getattr(run_module, "_apply_text_control_profile_words_per_sec")
)


class TestTextControlProfile(unittest.TestCase):
    def test_fast_tempo_increases_words_per_sec(self) -> None:
        result = apply_words_per_sec(
            base_words_per_sec=2.5,
            text_control_profile={"tempo": "fast_short"},
        )
        self.assertEqual(result, 2.7)

    def test_slow_tempo_reduces_words_per_sec(self) -> None:
        result = apply_words_per_sec(
            base_words_per_sec=2.5,
            text_control_profile={"tempo": "slow_deliberate"},
        )
        self.assertEqual(result, 2.25)


if __name__ == "__main__":
    _ = unittest.main()
