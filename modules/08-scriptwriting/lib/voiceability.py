from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class VoiceabilityResult:
    max_sentence_words: int
    hard_words: list[str]
    pronunciation_notes: dict[str, str]


def analyze_voiceability(text: str) -> VoiceabilityResult:
    sentences = _split_sentences(text)
    max_sentence_words = 0
    hard_words: list[str] = []
    seen: set[str] = set()

    for sentence in sentences:
        words = _sentence_words(sentence)
        if len(words) > max_sentence_words:
            max_sentence_words = len(words)
        for index, word in enumerate(words):
            if _is_hard_word(word, is_sentence_start=(index == 0)):
                if word not in seen:
                    hard_words.append(word)
                    seen.add(word)

    notes = {word: word for word in hard_words}
    return VoiceabilityResult(
        max_sentence_words=max_sentence_words,
        hard_words=hard_words,
        pronunciation_notes=notes,
    )


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"[.!?]+|\n+", text)
    return [part.strip() for part in parts if part.strip()]


def _sentence_words(sentence: str) -> list[str]:
    raw_words = sentence.split()
    words: list[str] = []
    for raw in raw_words:
        cleaned = raw.strip(" \t\n\r\"'“”‘’,.;:!?()[]{}")
        if cleaned:
            words.append(cleaned)
    return words


def _is_hard_word(word: str, *, is_sentence_start: bool) -> bool:
    if len(word) > 12:
        return True
    if any(ord(ch) > 127 for ch in word):
        return True
    if not is_sentence_start and any(ch.isupper() for ch in word):
        return True
    return False
