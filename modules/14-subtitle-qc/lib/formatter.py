from __future__ import annotations

import re
from typing import TypedDict

JsonDict = dict[str, object]


class SubtitleEntry(TypedDict):
    index: int
    start_sec: float
    end_sec: float
    text: str
    segment_id: str
    sentence_index: int


def format_srt(entries: list[SubtitleEntry]) -> str:
    blocks: list[str] = []
    for idx, entry in enumerate(entries, start=1):
        start_text = _format_timestamp(_as_float(entry.get("start_sec"), default=0.0), sep=",")
        end_text = _format_timestamp(_as_float(entry.get("end_sec"), default=0.0), sep=",")
        text = _as_str(entry.get("text"), default="").strip()
        blocks.append(f"{idx}\n{start_text} --> {end_text}\n{text}")
    return "\n\n".join(blocks).strip() + "\n"


def format_vtt(entries: list[SubtitleEntry]) -> str:
    blocks: list[str] = ["WEBVTT", ""]
    for entry in entries:
        start_text = _format_timestamp(_as_float(entry.get("start_sec"), default=0.0), sep=".")
        end_text = _format_timestamp(_as_float(entry.get("end_sec"), default=0.0), sep=".")
        text = _as_str(entry.get("text"), default="").strip()
        blocks.append(f"{start_text} --> {end_text}")
        blocks.append(text)
        blocks.append("")
    return "\n".join(blocks).strip() + "\n"


def validate_srt(content: str) -> bool:
    text = content.strip()
    if not text:
        return False
    blocks = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    expected_idx = 1
    for block in blocks:
        lines = [line.rstrip() for line in block.splitlines() if line.strip()]
        if len(lines) < 3:
            return False
        if lines[0] != str(expected_idx):
            return False
        if not _is_valid_time_range(lines[1], srt=True):
            return False
        expected_idx += 1
    return True


def validate_vtt(content: str) -> bool:
    lines = content.splitlines()
    if not lines or lines[0].strip() != "WEBVTT":
        return False
    cue_lines = [line.strip() for line in lines[1:] if "-->" in line]
    if not cue_lines:
        return False
    for line in cue_lines:
        if not _is_valid_time_range(line, srt=False):
            return False
    return True


def _is_valid_time_range(line: str, *, srt: bool) -> bool:
    parts = [item.strip() for item in line.split("-->")]
    if len(parts) != 2:
        return False
    left = _parse_timestamp(parts[0], srt=srt)
    right = _parse_timestamp(parts[1], srt=srt)
    if left is None or right is None:
        return False
    return right >= left


def _parse_timestamp(value: str, *, srt: bool) -> float | None:
    pattern = r"^(\d{2}):(\d{2}):(\d{2})([,.])(\d{3})$"
    match = re.match(pattern, value)
    if match is None:
        return None
    sep = match.group(4)
    if srt and sep != ",":
        return None
    if not srt and sep != ".":
        return None
    hours = int(match.group(1))
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    millis = int(match.group(5))
    total = (hours * 3600) + (minutes * 60) + seconds + (millis / 1000.0)
    return total


def _format_timestamp(value: float, *, sep: str) -> str:
    clamped = max(0.0, value)
    millis_total = int(round(clamped * 1000.0))
    hours = millis_total // 3_600_000
    rem = millis_total % 3_600_000
    minutes = rem // 60_000
    rem = rem % 60_000
    seconds = rem // 1000
    millis = rem % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{sep}{millis:03d}"


def _as_float(value: object, *, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default
