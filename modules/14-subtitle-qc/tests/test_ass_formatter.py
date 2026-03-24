from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ass_mod = import_module("lib.ass_formatter")
format_ass = cast(Callable[..., str], ass_mod.format_ass)
check_font_availability = cast(Callable[[], dict[str, object]], ass_mod.check_font_availability)

JsonDict = dict[str, object]

_SAMPLE_PRIMARY: list[JsonDict] = [
    {"index": 1, "start_sec": 0.0, "end_sec": 2.5, "text": "Hello world."},
    {"index": 2, "start_sec": 3.0, "end_sec": 5.0, "text": "Second line."},
]

_SAMPLE_TRANSLATED_ZH: list[JsonDict] = [
    {"index": 1, "start_sec": 0.0, "end_sec": 2.5, "text": "你好世界。"},
    {"index": 2, "start_sec": 3.0, "end_sec": 5.0, "text": "第二行。"},
]

_SAMPLE_PRIMARY_ZH: list[JsonDict] = [
    {"index": 1, "start_sec": 1.0, "end_sec": 3.0, "text": "这是中文主字幕。"},
]

_SAMPLE_TRANSLATED_EN: list[JsonDict] = [
    {"index": 1, "start_sec": 1.0, "end_sec": 3.0, "text": "This is the translated subtitle."},
]


def test_font_check_skipped_when_fc_list_unavailable() -> None:
    with patch("shutil.which", return_value=None):
        result = check_font_availability()
    assert result["status"] == "skipped"
    assert isinstance(result["font"], str)
    assert result["font"] != ""
    assert "reason" in result


def test_format_ass_single_language_no_translated_style() -> None:
    content = format_ass(
        _SAMPLE_PRIMARY,
        None,
        primary_language="en",
        primary_position="bottom",
    )
    assert "Style: Primary," in content
    assert "Style: Translated," not in content
    assert "Dialogue: 0," in content
    lines = content.split("\n")
    dialogue_lines = [l for l in lines if l.startswith("Dialogue:")]
    assert len(dialogue_lines) == 2
    assert all(",Primary," in d for d in dialogue_lines)


def test_format_ass_en_primary_zh_translated_positions() -> None:
    content = format_ass(
        _SAMPLE_PRIMARY,
        _SAMPLE_TRANSLATED_ZH,
        primary_language="en",
        primary_position="bottom",
        translated_language="zh",
        translated_position="top",
    )
    assert "Style: Primary," in content
    assert "Style: Translated," in content

    lines = content.split("\n")
    primary_style = [l for l in lines if l.startswith("Style: Primary,")][0]
    translated_style = [l for l in lines if l.startswith("Style: Translated,")][0]

    primary_parts = primary_style.split(",")
    translated_parts = translated_style.split(",")

    assert primary_parts[2] == "46"
    assert translated_parts[2] == "58"

    assert primary_parts[-5] == "2"
    assert translated_parts[-5] == "8"


def test_format_ass_zh_primary_en_translated_positions() -> None:
    content = format_ass(
        _SAMPLE_PRIMARY_ZH,
        _SAMPLE_TRANSLATED_EN,
        primary_language="zh",
        primary_position="bottom",
        translated_language="en",
        translated_position="top",
    )
    lines = content.split("\n")
    primary_style = [l for l in lines if l.startswith("Style: Primary,")][0]
    translated_style = [l for l in lines if l.startswith("Style: Translated,")][0]

    primary_parts = primary_style.split(",")
    translated_parts = translated_style.split(",")

    assert primary_parts[2] == "58"
    assert translated_parts[2] == "46"

    assert primary_parts[-5] == "2"
    assert translated_parts[-5] == "8"


def test_format_ass_dialogue_events_count() -> None:
    content = format_ass(
        _SAMPLE_PRIMARY,
        _SAMPLE_TRANSLATED_ZH,
        primary_language="en",
        primary_position="bottom",
        translated_language="zh",
        translated_position="top",
    )
    lines = content.split("\n")
    dialogue_lines = [l for l in lines if l.startswith("Dialogue:")]
    primary_dialogues = [d for d in dialogue_lines if ",Primary," in d]
    translated_dialogues = [d for d in dialogue_lines if ",Translated," in d]
    assert len(primary_dialogues) == 2
    assert len(translated_dialogues) == 2


def test_format_ass_time_format() -> None:
    content = format_ass(
        [{"index": 1, "start_sec": 3661.55, "end_sec": 3665.0, "text": "Test"}],
        None,
        primary_language="en",
        primary_position="bottom",
    )
    assert "1:01:01.55" in content
    assert "1:01:05.00" in content


def test_format_ass_newline_escape() -> None:
    content = format_ass(
        [{"index": 1, "start_sec": 0.0, "end_sec": 1.0, "text": "Line one\nLine two"}],
        None,
        primary_language="en",
        primary_position="bottom",
    )
    assert "\\N" in content
    assert "Line one\\NLine two" in content


def test_format_ass_script_info_section() -> None:
    content = format_ass(
        _SAMPLE_PRIMARY,
        None,
        primary_language="en",
        primary_position="bottom",
    )
    assert "[Script Info]" in content
    assert "PlayResX: 1920" in content
    assert "PlayResY: 1080" in content
    assert "[V4+ Styles]" in content
    assert "[Events]" in content
