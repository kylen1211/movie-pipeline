from __future__ import annotations

import re
from typing import TypedDict, cast

JsonDict = dict[str, object]


class SubtitleEntry(TypedDict):
    index: int
    start_sec: float
    end_sec: float
    text: str
    segment_id: str
    sentence_index: int


def generate_subtitles(
    timestamps_data: JsonDict,
    script_data: JsonDict,
    params: JsonDict,
) -> list[SubtitleEntry]:
    _ = script_data
    _ = params
    segments = _as_list_of_dicts(timestamps_data.get("segments"))
    entries: list[SubtitleEntry] = []
    seq = 1

    for segment in segments:
        segment_id = _as_str(segment.get("id"), default="")
        segment_offset = _as_float(segment.get("offset_sec"), default=0.0)
        sentences = _as_list_of_dicts(segment.get("sentences"))
        for sentence_index, sentence in enumerate(sentences):
            sentence_offset = _as_float(sentence.get("offset_sec"), default=0.0)
            sentence_duration = max(0.0, _as_float(sentence.get("duration_sec"), default=0.0))
            start_sec = _resolve_sentence_start(
                segment_offset=segment_offset, sentence_offset=sentence_offset
            )
            text = _as_str(sentence.get("text"), default="").strip()
            if not text:
                continue
            parts = _split_sentence_into_cues(text, sentence_duration=sentence_duration)
            if len(parts) == 1:
                entries.append(
                    SubtitleEntry(
                        index=seq,
                        start_sec=round(start_sec, 3),
                        end_sec=round(max(start_sec, start_sec + sentence_duration), 3),
                        text=text,
                        segment_id=segment_id,
                        sentence_index=sentence_index,
                    )
                )
                seq += 1
                continue

            total_words = max(1, sum(_word_count(part) for part in parts))
            cursor = start_sec
            for index, part in enumerate(parts):
                words = _word_count(part)
                part_duration = sentence_duration * (float(words) / float(total_words))
                part_end = (
                    start_sec + sentence_duration
                    if index == len(parts) - 1
                    else cursor + part_duration
                )
                entries.append(
                    SubtitleEntry(
                        index=seq,
                        start_sec=round(cursor, 3),
                        end_sec=round(max(cursor, part_end), 3),
                        text=part,
                        segment_id=segment_id,
                        sentence_index=sentence_index,
                    )
                )
                seq += 1
                cursor = part_end
    return entries


def _resolve_sentence_start(*, segment_offset: float, sentence_offset: float) -> float:
    if sentence_offset >= segment_offset - 0.2:
        return max(0.0, sentence_offset)
    return max(0.0, segment_offset + sentence_offset)


def _split_sentence_into_cues(text: str, *, sentence_duration: float) -> list[str]:
    normalized = " ".join(text.split())
    if not normalized:
        return []

    if len(normalized) <= 84:
        return [normalized]

    preferred_max_parts = _preferred_max_parts(normalized, sentence_duration)

    comma_parts = [part.strip() for part in re.split(r"(?<=[,;:])\s+", normalized) if part.strip()]
    if len(comma_parts) > 1:
        return _coalesce_parts(comma_parts, max_parts=preferred_max_parts)

    words = normalized.split(" ")
    if len(words) <= 10:
        return [normalized]

    phrase_parts = _split_on_phrase_boundaries(words)
    if phrase_parts:
        return _coalesce_parts(phrase_parts, max_parts=preferred_max_parts)

    chunks: list[str] = []
    current: list[str] = []
    for word in words:
        current.append(word)
        if len(current) >= 7:
            chunks.append(" ".join(current).strip())
            current = []
    if current:
        chunks.append(" ".join(current).strip())

    return _coalesce_parts(
        chunks if len(chunks) > 1 else [normalized], max_parts=preferred_max_parts
    )


def _preferred_max_parts(text: str, sentence_duration: float) -> int:
    word_count = _word_count(text)
    if word_count <= 12 or sentence_duration <= 4.2:
        # Author: Jimi — CPS density override for high-density short sentences
        char_count = len(text.replace(" ", ""))
        cps = char_count / max(0.1, sentence_duration)
        if cps > 15.0 and word_count > 8:
            return 2
        return 1
    if word_count <= 24 or sentence_duration <= 6.5:
        return 2
    return 3


def _split_on_phrase_boundaries(words: list[str]) -> list[str]:
    boundary_tokens = {
        "and",
        "but",
        "because",
        "while",
        "before",
        "after",
        "into",
        "through",
        "until",
    }
    parts: list[str] = []
    current: list[str] = []
    for index, word in enumerate(words):
        current.append(word)
        token = word.lower().strip(",.;:!?\"'")
        remaining = len(words) - index - 1
        if token in boundary_tokens and len(current) >= 4 and remaining >= 3:
            parts.append(" ".join(current).strip())
            current = []
            continue
        if len(current) >= 8 and remaining >= 4:
            parts.append(" ".join(current).strip())
            current = []
    if current:
        parts.append(" ".join(current).strip())
    return parts if len(parts) > 1 else []


def _coalesce_parts(parts: list[str], *, max_parts: int) -> list[str]:
    normalized = [part.strip() for part in parts if part.strip()]
    if len(normalized) <= 1:
        return normalized

    while len(normalized) > max_parts:
        shortest_index = min(range(len(normalized)), key=lambda idx: len(normalized[idx]))
        if shortest_index == 0:
            normalized[1] = f"{normalized[0]} {normalized[1]}".strip()
            _ = normalized.pop(0)
            continue
        normalized[shortest_index - 1] = (
            f"{normalized[shortest_index - 1]} {normalized[shortest_index]}".strip()
        )
        _ = normalized.pop(shortest_index)

    return normalized


def _word_count(text: str) -> int:
    return len([word for word in text.split() if word])


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default


def _as_float(value: object, *, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _as_list_of_dicts(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    output: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            output.append(cast(JsonDict, item))
    return output
