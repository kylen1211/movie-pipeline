from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

formatter = import_module("lib.formatter")
format_srt = cast(Callable[[object], str], formatter.format_srt)
format_vtt = cast(Callable[[object], str], formatter.format_vtt)
validate_srt = cast(Callable[[str], bool], formatter.validate_srt)
validate_vtt = cast(Callable[[str], bool], formatter.validate_vtt)


def test_format_srt_and_validate_round_trip() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 1.25,
            "text": "Hello world.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]

    content = format_srt(entries)

    assert "00:00:00,000 --> 00:00:01,250" in content
    assert validate_srt(content) is True


def test_format_vtt_and_validate_round_trip() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 10.5,
            "end_sec": 12.0,
            "text": "Line one.\nLine two.",
            "segment_id": "seg_002",
            "sentence_index": 0,
        }
    ]

    content = format_vtt(entries)

    assert content.startswith("WEBVTT")
    assert "00:00:10.500 --> 00:00:12.000" in content
    assert validate_vtt(content) is True


def test_validate_srt_rejects_invalid_sequence() -> None:
    invalid_srt = "2\n00:00:00,000 --> 00:00:01,000\nBad index\n"
    assert validate_srt(invalid_srt) is False


def test_validate_vtt_rejects_missing_header() -> None:
    invalid_vtt = "00:00:00.000 --> 00:00:01.000\nNo header\n"
    assert validate_vtt(invalid_vtt) is False
