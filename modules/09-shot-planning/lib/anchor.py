from __future__ import annotations

import dataclasses
import re
from typing import cast

JsonDict = dict[str, object]

_STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "has",
    "he",
    "in",
    "is",
    "it",
    "its",
    "of",
    "on",
    "that",
    "the",
    "to",
    "was",
    "were",
    "will",
    "with",
}

# Cinematographic directives — valid for shot composition but useless
# for semantic matching against scene_index summaries. — Jimi
_SHOT_DIRECTIVES = {
    "wide-shot",
    "medium-shot",
    "close-up",
    "closeup",
    "extreme-close-up",
    "tracking-shot",
    "cross-dissolve",
    "dissolve",
    "fade-in",
    "fade-out",
    "slow-motion",
    "time-lapse",
    "pan",
    "tilt",
    "zoom",
    "handheld",
    "steadicam",
    "overhead",
    "pov",
}


@dataclasses.dataclass
class ShotCandidate:
    shot_id: str
    sequence_id: str
    in_point: float
    out_point: float
    confidence: float
    route: str
    match_details: JsonDict
    fallback_type: str | None
    original_sequence_id: str
    target_duration_sec: float
    source_verified: bool
    fallback_applied: bool

    def to_dict(self) -> JsonDict:
        return {
            "shot_id": self.shot_id,
            "sequence_id": self.sequence_id,
            "in_point": round(self.in_point, 3),
            "out_point": round(self.out_point, 3),
            "confidence": round(self.confidence, 3),
            "route": self.route,
            "match_details": self.match_details,
            "fallback_type": self.fallback_type,
            "original_sequence_id": self.original_sequence_id,
            "target_duration_sec": round(self.target_duration_sec, 3),
            "source_verified": self.source_verified,
            "fallback_applied": self.fallback_applied,
        }


def extract_keywords(segment_text: str, raw_keywords: list[str] | None = None) -> list[str]:
    text_kw: list[str] = []
    if segment_text:
        tokens = cast(list[str], re.findall(r"[A-Za-z][A-Za-z\-']+", segment_text.lower()))
        text_kw = [t for t in tokens if len(t) >= 4 and t not in _STOP_WORDS]

    if raw_keywords:
        prepared = [kw.strip().lower() for kw in raw_keywords if kw.strip()]
        filtered = [kw for kw in prepared if kw not in _SHOT_DIRECTIVES]
        return _dedup_keywords(filtered + text_kw)

    return _dedup_keywords(text_kw)


def anchor_by_subtitle(
    segment_text: str,
    keywords: list[str],
    sequences: list[JsonDict],
    min_confidence: float,
    time_range: tuple[float, float] | None = None,
) -> list[ShotCandidate]:
    resolved_keywords = extract_keywords(segment_text, keywords)
    if not resolved_keywords:
        return []

    floor = max(0.0, min(0.5, min_confidence))
    start_limit, end_limit = _resolve_time_range(time_range)
    candidates: list[ShotCandidate] = []
    for seq in sequences:
        sequence_id = str(seq.get("id", ""))
        if not sequence_id:
            continue
        if end_limit > start_limit:
            seq_start = _as_float(seq.get("start_sec"))
            seq_end = _as_float(seq.get("end_sec"))
            if seq_end <= start_limit or seq_start >= end_limit:
                continue

        dialogue_texts, summary_texts = _collect_anchor_texts(seq)
        character_names = _collect_character_names(seq)
        all_texts = dialogue_texts + summary_texts
        if not all_texts and not character_names:
            continue

        dialogue_exact: set[str] = set()
        dialogue_partial: set[str] = set()
        summary_exact: set[str] = set()
        summary_partial: set[str] = set()
        character_exact: set[str] = set()
        best_match_text = ""

        for text in dialogue_texts:
            _match_keywords_in_text(
                text,
                resolved_keywords,
                dialogue_exact,
                dialogue_partial,
            )
            if not best_match_text and (dialogue_exact or dialogue_partial):
                best_match_text = text

        for text in summary_texts:
            _match_keywords_in_text(
                text,
                resolved_keywords,
                summary_exact,
                summary_partial,
            )
            if not best_match_text and (summary_exact or summary_partial):
                best_match_text = text

        # P4: Match characters via both resolved_keywords AND segment_text
        # so character matching fires even when the character name is not
        # in shot_hint_keywords. — Jimi
        for keyword in resolved_keywords:
            if keyword in character_names:
                character_exact.add(keyword)
        for name in _extract_mentioned_characters(segment_text, character_names):
            character_exact.add(name)

        all_matched = sorted(
            dialogue_exact | dialogue_partial | summary_exact | summary_partial | character_exact
        )
        if not all_matched:
            continue

        has_dialogue_hit = bool(dialogue_exact or dialogue_partial)
        has_summary_hit = bool(summary_exact or summary_partial)
        has_character_hit = bool(character_exact)
        has_exact = bool(dialogue_exact or summary_exact or character_exact)

        if has_dialogue_hit and has_summary_hit:
            base = 0.9
        elif has_dialogue_hit:
            base = 0.8 if dialogue_exact else 0.5
        elif has_summary_hit:
            base = 0.6 if summary_exact else 0.4
        elif has_character_hit:
            base = 0.55
        else:
            base = 0.4

        score = min(0.95, base + max(0, len(all_matched) - 1) * 0.05)
        if score < floor:
            continue

        match_source = (
            "dialogue+summary"
            if has_dialogue_hit and has_summary_hit
            else "dialogue"
            if has_dialogue_hit
            else "summary"
            if has_summary_hit
            else "character"
        )

        shots = _as_list_of_dicts(seq.get("shots"))
        for shot in shots:
            shot_id = str(shot.get("id", "")).strip()
            if not shot_id:
                continue
            in_point = _as_float(shot.get("start_sec"))
            out_point = _as_float(shot.get("end_sec"))
            if out_point <= in_point:
                continue
            candidates.append(
                ShotCandidate(
                    shot_id=shot_id,
                    sequence_id=sequence_id,
                    in_point=in_point,
                    out_point=out_point,
                    confidence=score,
                    route="subtitle_anchor",
                    match_details={
                        "keywords_matched": all_matched,
                        "match_source": match_source,
                        "dialogue_text": best_match_text,
                    },
                    fallback_type=None,
                    original_sequence_id=sequence_id,
                    target_duration_sec=max(0.0, out_point - in_point),
                    source_verified=True,
                    fallback_applied=False,
                )
            )

    candidates.sort(key=lambda item: (-item.confidence, item.in_point, item.shot_id))
    return candidates


def _resolve_time_range(value: tuple[float, float] | None) -> tuple[float, float]:
    if value is None:
        return (0.0, 0.0)
    start, end = value
    if end <= start:
        return (0.0, 0.0)
    return (start, end)


def _collect_anchor_texts(sequence: JsonDict) -> tuple[list[str], list[str]]:
    """Collect matchable texts from a sequence, separated by source tier.

    Returns (dialogue_texts, summary_texts) so callers can score
    dialogue matches higher than summary matches. — Jimi
    """
    dialogue_texts: list[str] = []
    summary_texts: list[str] = []
    seen: set[str] = set()

    # Tier 1: ASR dialogue (highest reliability)
    dialogue_summary = str(sequence.get("dialogue_summary", "")).strip()
    if dialogue_summary:
        seen.add(dialogue_summary)
        dialogue_texts.append(dialogue_summary)
    for dialogue in _as_list_of_dicts(sequence.get("dialogue_segments")):
        text = str(dialogue.get("text", "")).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        dialogue_texts.append(text)

    # Tier 2: Stage 5 LLM summary (visual semantic description)
    summary = str(sequence.get("summary", "")).strip()
    if summary and summary not in seen:
        seen.add(summary)
        summary_texts.append(summary)

    return dialogue_texts, summary_texts


def _collect_character_names(sequence: JsonDict) -> set[str]:
    """Extract lowercased character names for precise entity matching. — Jimi"""
    raw = sequence.get("characters")
    if not isinstance(raw, list):
        return set()
    return {
        str(name).strip().lower()
        for name in cast(list[object], raw)
        if isinstance(name, str) and name.strip()
    }


def _extract_mentioned_characters(
    segment_text: str,
    character_names: set[str],
) -> set[str]:
    """Return character names from *character_names* that appear in *segment_text*."""
    if not segment_text or not character_names:
        return set()
    text_lower = segment_text.lower()
    return {name for name in character_names if name in text_lower}


def _match_keywords_in_text(
    text: str,
    keywords: list[str],
    exact_hits: set[str],
    partial_hits: set[str],
) -> None:
    if not text:
        return
    text_lower = text.lower()
    words = cast(list[str], re.findall(r"[A-Za-z][A-Za-z\-']+", text_lower))
    word_set = set(words)
    for keyword in keywords:
        kw_parts = keyword.split()
        if len(kw_parts) > 1:
            if all(part in word_set for part in kw_parts):
                exact_hits.add(keyword)
            continue

        if keyword in word_set:
            exact_hits.add(keyword)
            continue

        hyphen_parts = keyword.split("-") if "-" in keyword else []
        if len(hyphen_parts) >= 2:
            matched_parts = [p for p in hyphen_parts if p in word_set]
            if len(matched_parts) == len(hyphen_parts):
                exact_hits.add(keyword)
            elif matched_parts:
                partial_hits.add(keyword)
            continue

        if any(keyword in word and keyword != word for word in words):
            partial_hits.add(keyword)


def _dedup_keywords(keywords: list[str]) -> list[str]:
    unique: list[str] = []
    seen: set[str] = set()
    for keyword in keywords:
        if keyword in seen:
            continue
        seen.add(keyword)
        unique.append(keyword)
    return unique


def _as_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0


def _as_list_of_dicts(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    result: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result
