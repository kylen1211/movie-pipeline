from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

generator = import_module("lib.generator")
generate_subtitles = cast(
    Callable[[object, object, object], list[dict[str, object]]],
    generator.generate_subtitles,
)


def test_generate_subtitles_from_sentence_timestamps() -> None:
    timestamps_data = {
        "segments": [
            {
                "id": "seg_001",
                "offset_sec": 0.0,
                "sentences": [
                    {"text": "Hello world.", "offset_sec": 0.0, "duration_sec": 1.5},
                    {"text": "Second sentence.", "offset_sec": 1.5, "duration_sec": 2.0},
                ],
            }
        ]
    }
    script_data = {"segments": [{"id": "seg_001", "text": "Hello world. Second sentence."}]}
    params = {"language": "en"}

    entries = generate_subtitles(timestamps_data, script_data, params)

    assert len(entries) == 2
    assert entries[0]["index"] == 1
    assert entries[0]["start_sec"] == 0.0
    assert entries[0]["end_sec"] == 1.5
    assert entries[0]["text"] == "Hello world."
    assert entries[0]["segment_id"] == "seg_001"
    assert entries[0]["sentence_index"] == 0


def test_generate_subtitles_supports_global_sentence_offsets() -> None:
    timestamps_data = {
        "segments": [
            {
                "id": "seg_002",
                "offset_sec": 10.0,
                "sentences": [
                    {"text": "Global time sentence.", "offset_sec": 10.2, "duration_sec": 1.0}
                ],
            }
        ]
    }

    entries = generate_subtitles(timestamps_data, {}, {})

    assert len(entries) == 1
    assert entries[0]["start_sec"] == 10.2
    assert entries[0]["end_sec"] == 11.2


def test_generate_subtitles_splits_long_sentence_into_phrase_cues() -> None:
    dense_sentence = (
        "A larger dragon crashes into the frame and tears that fragile routine apart in seconds, "
        "leaving everyone scrambling for cover."
    )
    timestamps_data = {
        "segments": [
            {
                "id": "seg_001",
                "offset_sec": 0.0,
                "sentences": [
                    {
                        "text": dense_sentence,
                        "offset_sec": 0.0,
                        "duration_sec": 4.0,
                    }
                ],
            }
        ]
    }

    entries = generate_subtitles(timestamps_data, {}, {})

    assert len(entries) >= 2
    assert entries[0]["sentence_index"] == 0
    assert entries[1]["sentence_index"] == 0
    assert entries[0]["start_sec"] == 0.0
    assert entries[-1]["end_sec"] == 4.0


def test_generate_subtitles_prefers_phrase_boundary_split() -> None:
    timestamps_data = {
        "segments": [
            {
                "id": "seg_002",
                "offset_sec": 0.0,
                "sentences": [
                    {
                        "text": "A larger dragon crashes into the frame and tears that fragile routine apart in seconds.",
                        "offset_sec": 0.0,
                        "duration_sec": 4.0,
                    }
                ],
            }
        ]
    }

    entries = generate_subtitles(timestamps_data, {}, {})

    texts = [cast(str, entry["text"]) for entry in entries]
    assert any("crashes into" in text for text in texts)
    assert any("fragile routine apart in seconds." in text for text in texts)


def test_generate_subtitles_keeps_short_sentence_as_single_cue() -> None:
    timestamps_data = {
        "segments": [
            {
                "id": "seg_003",
                "offset_sec": 0.0,
                "sentences": [
                    {
                        "text": "That warning matters because the movie immediately jumps backward.",
                        "offset_sec": 0.0,
                        "duration_sec": 4.5,
                    }
                ],
            }
        ]
    }

    entries = generate_subtitles(timestamps_data, {}, {})

    assert len(entries) == 1


def test_generate_subtitles_limits_medium_sentence_to_two_cues() -> None:
    timestamps_data = {
        "segments": [
            {
                "id": "seg_004",
                "offset_sec": 0.0,
                "sentences": [
                    {
                        "text": "The final walk away is devastating because nothing in it feels resolved.",
                        "offset_sec": 0.0,
                        "duration_sec": 3.6,
                    }
                ],
            }
        ]
    }

    entries = generate_subtitles(timestamps_data, {}, {})

    assert len(entries) <= 2
