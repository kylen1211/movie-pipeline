from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

JsonDict = dict[str, object]

run_module = importlib.import_module("run")
derive_effective_text_controls = cast(
    Callable[..., JsonDict], getattr(run_module, "_derive_effective_text_controls")
)


class TestTextControlProfile(unittest.TestCase):
    def test_fast_short_profile_updates_generation_controls(self) -> None:
        result = derive_effective_text_controls(
            params={"target_wpm": 150, "max_sentence_words": 25},
            text_control_profile={
                "tempo": "fast_short",
                "sentence_length_preference": "short_dominant",
            },
            language="en",
        )

        self.assertEqual(result["target_wpm"], 165)
        self.assertEqual(result["max_sentence_words"], 18)

    def test_missing_profile_keeps_manifest_defaults(self) -> None:
        result = derive_effective_text_controls(
            params={"target_wpm": 152, "max_sentence_words": 22},
            text_control_profile=None,
            language="en",
        )

        self.assertEqual(result["target_wpm"], 152)
        self.assertEqual(result["max_sentence_words"], 22)


if __name__ == "__main__":
    _ = unittest.main()
