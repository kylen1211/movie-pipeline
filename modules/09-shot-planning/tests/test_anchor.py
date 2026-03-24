from __future__ import annotations

import sys
import unittest
from importlib import import_module
from pathlib import Path
from typing import Callable, Protocol, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

JsonDict = dict[str, object]


class _ShotCandidateProto(Protocol):
    route: str
    confidence: float

    def to_dict(self) -> JsonDict: ...


anchor_module = import_module("lib.anchor")
anchor_by_subtitle = cast(
    Callable[[str, list[str], list[JsonDict], float], list[_ShotCandidateProto]],
    getattr(anchor_module, "anchor_by_subtitle"),
)


class TestAnchorBySubtitle(unittest.TestCase):
    def test_exact_keyword_match_from_dialogue(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_001",
                "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 8.0}],
                "dialogue_segments": [
                    {"text": "We have main engine start now."},
                    {"text": "Engine pressure looks good."},
                ],
            }
        ]

        candidates = anchor_by_subtitle(
            "Launch sequence starts.",
            ["main engine", "pressure"],
            sequences,
            0.3,
        )

        candidate0 = candidates[0].to_dict()
        match_details = cast(JsonDict, candidate0["match_details"])
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidate0["route"], "subtitle_anchor")
        self.assertEqual(match_details["keywords_matched"], ["main engine", "pressure"])
        self.assertEqual(match_details["match_source"], "dialogue")
        self.assertEqual(candidate0["confidence"], 0.85)

    def test_partial_match_scoring(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_001",
                "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 5.0}],
                "dialogue_segments": [{"text": "Ignition sequence stable."}],
            }
        ]

        candidates = anchor_by_subtitle("", ["ignit"], sequences, 0.3)

        candidate0 = candidates[0].to_dict()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidate0["confidence"], 0.5)

    def test_no_match_returns_empty(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_001",
                "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 5.0}],
                "dialogue_segments": [{"text": "No overlap terms here."}],
            }
        ]

        candidates = anchor_by_subtitle("", ["shawshank"], sequences, 0.3)

        self.assertEqual(candidates, [])

    def test_summary_only_match_lower_confidence(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_029",
                "shots": [{"id": "shot_0032", "start_sec": 176.4, "end_sec": 177.6}],
                "dialogue_summary": "",
                "dialogue_segments": [],
                "summary": "Sintel gently nurses the baby dragon back to health.",
                "characters": ["Sintel", "Scales"],
            }
        ]

        candidates = anchor_by_subtitle("", ["dragon"], sequences, 0.3)

        self.assertEqual(len(candidates), 1)
        candidate0 = candidates[0].to_dict()
        match_details = cast(JsonDict, candidate0["match_details"])
        self.assertEqual(candidate0["route"], "subtitle_anchor")
        self.assertEqual(match_details["match_source"], "summary")
        self.assertEqual(candidate0["confidence"], 0.6)

    def test_dialogue_plus_summary_highest_confidence(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_001",
                "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 10.0}],
                "dialogue_segments": [{"text": "The dragon is coming closer."}],
                "summary": "A massive dragon swoops down toward the village.",
            }
        ]

        candidates = anchor_by_subtitle("", ["dragon"], sequences, 0.3)

        self.assertEqual(len(candidates), 1)
        candidate0 = candidates[0].to_dict()
        match_details = cast(JsonDict, candidate0["match_details"])
        self.assertEqual(match_details["match_source"], "dialogue+summary")
        self.assertEqual(candidate0["confidence"], 0.9)

    def test_character_name_exact_match(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_030",
                "shots": [{"id": "shot_0033", "start_sec": 180.0, "end_sec": 182.0}],
                "dialogue_summary": "",
                "dialogue_segments": [],
                "summary": "",
                "characters": ["Sintel", "Scales"],
            }
        ]

        candidates = anchor_by_subtitle("", ["scales"], sequences, 0.3)

        self.assertEqual(len(candidates), 1)
        candidate0 = candidates[0].to_dict()
        match_details = cast(JsonDict, candidate0["match_details"])
        self.assertEqual(match_details["match_source"], "character")
        self.assertEqual(candidate0["confidence"], 0.55)

    def test_summary_no_match_returns_empty(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_001",
                "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 5.0}],
                "dialogue_segments": [],
                "summary": "A quiet village scene with no relevant content.",
            }
        ]

        candidates = anchor_by_subtitle("", ["dragon"], sequences, 0.3)

        self.assertEqual(candidates, [])

    def test_dialogue_priority_over_summary(self) -> None:
        seq_dialogue: JsonDict = {
            "id": "seq_001",
            "shots": [{"id": "shot_0001", "start_sec": 0.0, "end_sec": 5.0}],
            "dialogue_segments": [{"text": "Watch out, dragon!"}],
            "summary": "",
        }
        seq_summary: JsonDict = {
            "id": "seq_002",
            "shots": [{"id": "shot_0002", "start_sec": 10.0, "end_sec": 15.0}],
            "dialogue_segments": [],
            "summary": "A dragon appears in the distance.",
        }

        candidates = anchor_by_subtitle("", ["dragon"], [seq_dialogue, seq_summary], 0.3)

        self.assertEqual(len(candidates), 2)
        self.assertGreater(candidates[0].confidence, candidates[1].confidence)
        details_0 = cast(JsonDict, candidates[0].to_dict()["match_details"])
        details_1 = cast(JsonDict, candidates[1].to_dict()["match_details"])
        self.assertEqual(details_0["match_source"], "dialogue")
        self.assertEqual(details_1["match_source"], "summary")


extract_keywords = cast(
    Callable[[str, list[str] | None], list[str]],
    getattr(anchor_module, "extract_keywords"),
)


class TestP1RawKwMergedWithTextKw(unittest.TestCase):
    """P1+P3: raw_keywords no longer override narration text keywords."""

    def test_raw_kw_merged_with_text_kw(self) -> None:
        segment_text = "The dragon attacks Sintel while she is dying."
        raw_kw = ["baby-dragon", "collapse", "close-up"]
        result = extract_keywords(segment_text, raw_kw)

        self.assertIn("baby-dragon", result)
        self.assertIn("dragon", result)
        self.assertIn("sintel", result)
        self.assertIn("dying", result)
        self.assertNotIn("close-up", result)
        self.assertIn("collapse", result)


class TestP2HyphenatedKeyword(unittest.TestCase):
    """P2: hyphenated compound keywords split and match component words."""

    def test_hyphenated_keyword_splits_and_matches(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_040",
                "shots": [{"id": "shot_0050", "start_sec": 600.0, "end_sec": 610.0}],
                "dialogue_segments": [],
                "summary": "Sintel gently nurses the baby dragon back to health.",
                "characters": ["Sintel", "Scales"],
            }
        ]

        candidates = anchor_by_subtitle(
            "The baby dragon scene.",
            ["baby-dragon"],
            sequences,
            0.3,
        )

        self.assertGreaterEqual(len(candidates), 1)
        candidate0 = candidates[0].to_dict()
        match_details = cast(JsonDict, candidate0["match_details"])
        matched = cast(list[str], match_details["keywords_matched"])
        self.assertIn("baby-dragon", matched)


class TestP3ShotDirectiveFiltered(unittest.TestCase):
    """P3: cinematographic directives filtered from keyword list."""

    def test_shot_directive_filtered_out(self) -> None:
        result = extract_keywords(
            "A quiet village scene.",
            ["wide-shot", "close-up", "village", "dissolve"],
        )

        self.assertNotIn("wide-shot", result)
        self.assertNotIn("close-up", result)
        self.assertNotIn("dissolve", result)
        self.assertIn("village", result)


class TestP4CharacterMatchIndependent(unittest.TestCase):
    """P4: character matching works even when name not in resolved keywords."""

    def test_character_match_independent_of_keywords(self) -> None:
        sequences: list[JsonDict] = [
            {
                "id": "seq_050",
                "shots": [{"id": "shot_0060", "start_sec": 700.0, "end_sec": 710.0}],
                "dialogue_segments": [],
                "summary": "",
                "characters": ["Sintel", "Scales"],
            }
        ]

        candidates = anchor_by_subtitle(
            "Sintel walks through the desert alone.",
            ["desert"],
            sequences,
            0.3,
        )

        self.assertGreaterEqual(len(candidates), 1)
        candidate0 = candidates[0].to_dict()
        match_details = cast(JsonDict, candidate0["match_details"])
        matched = cast(list[str], match_details["keywords_matched"])
        self.assertIn("sintel", matched)


if __name__ == "__main__":
    _ = unittest.main()
