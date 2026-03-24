from __future__ import annotations

import re

WordBoundary = dict[str, object]
SentenceTimestamp = dict[str, object]


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [part.strip() for part in parts if part.strip()]


def aggregate_word_boundaries(
    text: str,
    word_boundaries: list[WordBoundary],
    segment_duration_sec: float,
    *,
    spoken_text: str | None = None,
) -> list[SentenceTimestamp]:
    sentences = split_sentences(text)
    if not sentences:
        return []

    spoken_sentences = split_sentences(spoken_text or text)
    sentence_words = [_sentence_words(sentence) for sentence in sentences]
    spoken_sentence_words = [_sentence_words(sentence) for sentence in spoken_sentences]
    match_words = (
        spoken_sentence_words
        if len(spoken_sentence_words) == len(sentence_words)
        else sentence_words
    )
    total_words = sum(len(words) for words in sentence_words)
    boundaries = _normalize_boundaries(word_boundaries)

    if not boundaries:
        return _allocate_without_boundaries(
            sentences, sentence_words, total_words, segment_duration_sec
        )

    output: list[SentenceTimestamp] = []
    cursor = 0
    prev_end = 0.0

    for sentence, words, spoken_words in zip(sentences, sentence_words, match_words, strict=False):
        first_match: dict[str, object] | None = None
        last_match: dict[str, object] | None = None

        for raw_word in spoken_words:
            target = _normalize_word(raw_word)
            if not target:
                continue

            match_index: int | None = None
            for idx in range(cursor, len(boundaries)):
                boundary_word = _normalize_word(str(boundaries[idx].get("text", "")))
                if boundary_word == target:
                    match_index = idx
                    break

            if match_index is None:
                continue
            if first_match is None:
                first_match = boundaries[match_index]
            last_match = boundaries[match_index]
            cursor = match_index + 1

        proportion = _proportional_duration(len(words), total_words, segment_duration_sec)
        if first_match is None or last_match is None:
            offset = prev_end
            duration = proportion
        else:
            start = _as_float(first_match.get("offset_sec"), default=prev_end)
            end = _as_float(last_match.get("offset_sec"), default=start) + _as_float(
                last_match.get("duration_sec"), default=0.0
            )
            offset = max(prev_end, start)
            duration = max(0.0, end - offset)

        if offset > segment_duration_sec:
            offset = segment_duration_sec
        if offset + duration > segment_duration_sec:
            duration = max(0.0, segment_duration_sec - offset)

        prev_end = offset + duration
        output.append(
            {
                "text": sentence,
                "offset_sec": round(offset, 3),
                "duration_sec": round(duration, 3),
                "word_count": len(words),
            }
        )

    return output


def remap_timestamps_global(
    segment_timestamps: list[list[SentenceTimestamp]],
    segment_durations: list[float],
    pause_sec: float,
) -> list[dict[str, object]]:
    remapped: list[dict[str, object]] = []
    cumulative_duration = 0.0

    for index, sentences in enumerate(segment_timestamps):
        offset = cumulative_duration + float(index) * pause_sec
        remapped_sentences: list[SentenceTimestamp] = []
        for sentence in sentences:
            local_offset = _as_float(sentence.get("offset_sec"), default=0.0)
            remapped_sentences.append(
                {
                    "text": str(sentence.get("text", "")),
                    "offset_sec": round(offset + local_offset, 3),
                    "duration_sec": round(_as_float(sentence.get("duration_sec"), default=0.0), 3),
                    "word_count": _as_int(sentence.get("word_count"), default=0),
                }
            )

        duration = segment_durations[index] if index < len(segment_durations) else 0.0
        remapped.append(
            {
                "index": index,
                "offset_sec": round(offset, 3),
                "duration_sec": round(float(duration), 3),
                "sentences": remapped_sentences,
            }
        )
        cumulative_duration += float(duration)

    return remapped


def _normalize_boundaries(word_boundaries: list[WordBoundary]) -> list[dict[str, object]]:
    normalized: list[dict[str, object]] = []
    for item in word_boundaries:
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        offset_ms = _as_float(item.get("offset_ms"), default=0.0)
        duration_ms = _as_float(item.get("duration_ms"), default=0.0)
        normalized.append(
            {
                "text": text,
                "offset_sec": max(0.0, offset_ms / 1000.0),
                "duration_sec": max(0.0, duration_ms / 1000.0),
            }
        )
    return normalized


def _allocate_without_boundaries(
    sentences: list[str],
    sentence_words: list[list[str]],
    total_words: int,
    segment_duration_sec: float,
) -> list[SentenceTimestamp]:
    output: list[SentenceTimestamp] = []
    cursor = 0.0
    for idx, sentence in enumerate(sentences):
        words = sentence_words[idx]
        duration = _proportional_duration(len(words), total_words, segment_duration_sec)
        if idx == len(sentences) - 1:
            duration = max(0.0, segment_duration_sec - cursor)
        output.append(
            {
                "text": sentence,
                "offset_sec": round(cursor, 3),
                "duration_sec": round(duration, 3),
                "word_count": len(words),
            }
        )
        cursor += duration
    return output


def _sentence_words(sentence: str) -> list[str]:
    return [word for word in sentence.split() if word]


def _normalize_word(word: str) -> str:
    return word.lower().rstrip(".,!?;:\"')]}>")


def _proportional_duration(word_count: int, total_words: int, segment_duration_sec: float) -> float:
    if segment_duration_sec <= 0:
        return 0.0
    if total_words <= 0:
        return 0.0
    return segment_duration_sec * (float(word_count) / float(total_words))


def _as_float(value: object, *, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _as_int(value: object, *, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return default
    return default
