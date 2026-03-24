from __future__ import annotations

import json
import importlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Callable, Protocol, cast

from movie_pipeline.core.paths import PROJECT_ROOT

JsonDict = dict[str, object]

SUPPORTED_LANGUAGES = {"en", "zh"}

SCRIPT_QC_PARAMS: dict[str, dict[str, object]] = {
    "en": {"target_rate": 150, "max_sentence_units": 35, "unit": "words"},
    "zh": {"target_rate": 250, "max_sentence_units": 50, "unit": "chars"},
}


def count_text_units(text: str, language: str) -> int:
    """计算文本内容单位数。en=单词数, zh=CJK字符数。"""
    if language == "zh":
        # 直接计数 CJK 统一汉字（U+4E00-9FFF 基本区 + U+3400-4DBF 扩展A）
        return len(re.findall(r"[\u4e00-\u9fff\u3400-\u4dbf]", text))
    return len(text.split())


SHOT_TYPE_WORDS = frozenset(
    {
        "close-up",
        "wide-shot",
        "establishing",
        "action",
        "reaction",
        "over-shoulder",
        "pan",
        "tracking",
        "medium-shot",
        "aerial",
        "pov",
        "montage",
    }
)

VALID_EMOTIONS = frozenset(
    {"tension", "joy", "sadness", "surprise", "anger", "neutral", "humor", "awe"}
)


class _SchemaValidationError(Protocol):
    path: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_SchemaValidationError]: ...


class _SchemaValidatorFactory(Protocol):
    def __call__(self, schema: object) -> _SchemaValidator: ...


class _VoiceabilityData(Protocol):
    max_sentence_words: int
    hard_words: list[str]
    pronunciation_notes: dict[str, str]


_cliche_module = importlib.import_module("lib.cliche")
_voiceability_module = importlib.import_module("lib.voiceability")

detect_cliches = cast(
    Callable[[str, list[str]], list[str]], getattr(_cliche_module, "detect_cliches")
)
analyze_voiceability = cast(
    Callable[[str], _VoiceabilityData],
    getattr(_voiceability_module, "analyze_voiceability"),
)


@dataclass(frozen=True)
class QcResult:
    schema_valid: bool
    qc_checks: JsonDict
    overall_passed: bool
    needs_review: bool
    cliche_matches: list[str]


@dataclass(frozen=True)
class ConsistencyResult:
    character_names: dict[str, int]
    duplicate_sentences: list[JsonDict]
    unsupported_entities_count: int
    total_words_deviation_pct: float
    all_segments_passed: bool


def check_segment(
    segment: JsonDict,
    target_words: int,
    max_sentence_words: int,
    cliche_blacklist: list[str],
    language: str = "en",
) -> QcResult:
    text = _as_str(segment.get("text"), default="")
    actual_words = count_text_units(text, language)
    min_words = int(round(target_words * 0.8))
    max_words = int(round(target_words * 1.2))

    voiceability = analyze_voiceability(text)
    max_sentence = _as_int(voiceability.max_sentence_words, default=0)
    cliche_matches = detect_cliches(text, cliche_blacklist)

    visual_intent = _as_str(segment.get("visual_intent"), default="")
    shot_hints = _as_str_list(segment.get("shot_hint_keywords"))
    break_points = _as_int_list(segment.get("break_points"))
    emotion_label = _as_str(segment.get("emotion_label"), default="")

    planned_shots = segment.get("planned_shots")
    planned_shots_list = planned_shots if isinstance(planned_shots, list) else []
    transition_hints = segment.get("transition_hints")
    transition_hints_list = transition_hints if isinstance(transition_hints, list) else []
    pacing_intent = _as_str(segment.get("pacing_intent"), default="")
    duration_budget_sec_raw = segment.get("duration_budget_sec")
    duration_budget_val = (
        float(duration_budget_sec_raw) if isinstance(duration_budget_sec_raw, (int, float)) else 0.0
    )

    llm_only_fields: JsonDict = {
        "text": segment.get("text"),
        "word_count": segment.get("word_count"),
        "emotion_label": segment.get("emotion_label"),
        "visual_intent": segment.get("visual_intent"),
        "shot_hint_keywords": segment.get("shot_hint_keywords"),
        "break_points": segment.get("break_points"),
        "voiceability": segment.get("voiceability"),
        "planned_shots": segment.get("planned_shots"),
        "transition_hints": segment.get("transition_hints"),
        "pacing_intent": segment.get("pacing_intent"),
        "duration_budget_sec": segment.get("duration_budget_sec"),
    }
    schema_valid = _validate_single_segment_schema(llm_only_fields)
    word_count_ok = min_words <= actual_words <= max_words
    sentence_words_ok = max_sentence <= max_sentence_words
    cliche_ok = len(cliche_matches) == 0
    visual_ok = len(visual_intent.strip()) >= 10

    has_shot_type = any(item.lower() in SHOT_TYPE_WORDS for item in shot_hints)
    has_entity = any(item.lower() not in SHOT_TYPE_WORDS for item in shot_hints)
    shot_ok = len(shot_hints) >= 2 and has_shot_type and has_entity

    monotonic = _is_strictly_increasing(break_points)
    range_valid = all(1 <= bp <= max(1, actual_words - 2) for bp in break_points)
    break_points_ok = len(break_points) > 0 and monotonic and range_valid

    emotion_ok = emotion_label in VALID_EMOTIONS

    planned_shots_ok = len(planned_shots_list) >= 1
    pacing_intent_ok = len(pacing_intent.strip()) >= 5
    duration_budget_ok = 5.0 <= duration_budget_val <= 300.0

    checks: JsonDict = {
        "word_count": {
            "passed": word_count_ok,
            "actual": actual_words,
            "range": [min_words, max_words],
        },
        "max_sentence_words": {
            "passed": sentence_words_ok,
            "actual": max_sentence,
            "limit": max_sentence_words,
        },
        "cliche_count": {
            "passed": cliche_ok,
            "count": len(cliche_matches),
            "matches": cliche_matches,
        },
        "visual_intent": {"passed": visual_ok, "length": len(visual_intent.strip())},
        "shot_hint_keywords": {
            "passed": shot_ok,
            "count": len(shot_hints),
            "has_shot_type": has_shot_type,
            "has_entity": has_entity,
        },
        "break_points": {
            "passed": break_points_ok,
            "count": len(break_points),
            "monotonic": monotonic,
            "range_valid": range_valid,
        },
        "emotion_label": {"passed": emotion_ok, "value": emotion_label},
        "planned_shots": {
            "passed": planned_shots_ok,
            "count": len(planned_shots_list),
        },
        "pacing_intent": {
            "passed": pacing_intent_ok,
            "length": len(pacing_intent.strip()),
        },
        "duration_budget_sec": {
            "passed": duration_budget_ok,
            "value": duration_budget_val,
        },
        "schema": {"passed": schema_valid},
    }

    overall_passed = all(_check_passed(value) for value in checks.values())
    return QcResult(
        schema_valid=schema_valid,
        qc_checks=checks,
        overall_passed=overall_passed,
        needs_review=not overall_passed,
        cliche_matches=cliche_matches,
    )


def run_consistency_check(
    segments: list[JsonDict], target_words: int, *, outline_text: str = "", language: str = "en"
) -> ConsistencyResult:
    character_names: dict[str, int] = {}
    duplicate_sentences: list[JsonDict] = []
    total_words = 0
    allowed_outline_tokens = _extract_outline_tokens(outline_text, language)
    unsupported_entities_count = 0

    split_by_segment: list[list[str]] = []
    for segment in segments:
        text = _as_str(segment.get("text"), default="")
        total_words += _as_int(segment.get("word_count"), default=len(text.split()))
        names = _extract_character_names(text)
        for name in names:
            character_names[name] = character_names.get(name, 0) + 1
        split_by_segment.append(_split_sentences(text))
        unsupported_entities_count += len(
            _find_unsupported_entities(segment, allowed_outline_tokens, language)
        )

    for idx in range(len(split_by_segment) - 1):
        current_segment = split_by_segment[idx]
        for next_idx in range(idx + 1, len(split_by_segment)):
            next_segment = split_by_segment[next_idx]
            for sentence_a in current_segment:
                for sentence_b in next_segment:
                    if not _should_compare_sentence(sentence_a, sentence_b):
                        continue
                    similarity = _jaccard_similarity(sentence_a, sentence_b)
                    if similarity > 0.85:
                        duplicate_sentences.append(
                            {
                                "seg_a": f"seg_{idx + 1:03d}",
                                "seg_b": f"seg_{next_idx + 1:03d}",
                                "sentence_a": sentence_a,
                                "sentence_b": sentence_b,
                                "similarity": round(similarity, 3),
                            }
                        )

    if target_words <= 0:
        deviation_pct = 0.0
    else:
        deviation_pct = ((float(total_words) - float(target_words)) / float(target_words)) * 100.0

    all_segments_passed = True
    for segment in segments:
        quality_flags = segment.get("quality_flags")
        if not isinstance(quality_flags, dict):
            all_segments_passed = False
            break
        passed = cast(dict[str, object], quality_flags).get("passed")
        if not isinstance(passed, bool) or not passed:
            all_segments_passed = False
            break

    return ConsistencyResult(
        character_names=character_names,
        duplicate_sentences=duplicate_sentences,
        unsupported_entities_count=unsupported_entities_count,
        total_words_deviation_pct=round(deviation_pct, 3),
        all_segments_passed=(
            all_segments_passed
            and len(duplicate_sentences) == 0
            and unsupported_entities_count == 0
        ),
    )


def _validate_single_segment_schema(segment: JsonDict) -> bool:
    schema_path = PROJECT_ROOT / "prompts" / "08-scriptwriting" / "output.schema.json"
    with schema_path.open("r", encoding="utf-8") as f:
        schema_data = cast(object, json.load(f))
    module = importlib.import_module("jsonschema")
    validator_factory = cast(_SchemaValidatorFactory, getattr(module, "Draft202012Validator"))
    validator = validator_factory(schema_data)
    errors = list(validator.iter_errors(segment))
    return len(errors) == 0


def _extract_character_names(text: str) -> list[str]:
    pattern = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b")
    names: list[str] = []
    for match in pattern.finditer(text):
        value = match.group(1)
        if value.split()[0].lower() in _ENTITY_TOKEN_STOPWORDS:
            continue
        names.append(value)
    return names


_ENTITY_TOKEN_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "before",
        "but",
        "by",
        "every",
        "for",
        "food",
        "fire",
        "from",
        "he",
        "her",
        "his",
        "i",
        "if",
        "in",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "once",
        "or",
        "our",
        "she",
        "shelter",
        "that",
        "the",
        "their",
        "them",
        "there",
        "they",
        "this",
        "those",
        "to",
        "we",
        "what",
        "when",
        "where",
        "who",
        "with",
        "you",
    }
)


def _extract_outline_tokens(text: str, language: str) -> set[str]:
    if language == "zh":
        return _extract_cjk_substrings(text)
    tokens = cast(list[str], re.findall(r"[A-Za-z][A-Za-z'-]{2,}", text))
    return {token.lower() for token in tokens if token.lower() not in _ENTITY_TOKEN_STOPWORDS}


def _find_unsupported_entities(
    segment: JsonDict, allowed_outline_tokens: set[str], language: str
) -> list[str]:
    if not allowed_outline_tokens:
        return []
    unsupported: list[str] = []
    seen: set[str] = set()
    text = _as_str(segment.get("text"), default="")
    candidates = _extract_entity_candidates(text, language)
    if language == "zh":
        candidates.extend(_extract_voiceability_entities(segment))
    for candidate in candidates:
        normalized = candidate.strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        if _candidate_in_outline(normalized, allowed_outline_tokens, language):
            continue
        unsupported.append(normalized)
    return unsupported


def _extract_entity_candidates(text: str, language: str) -> list[str]:
    if language == "zh":
        return _extract_entity_candidates_zh(text)
    return _extract_entity_candidates_en(text)


def _extract_entity_candidates_en(text: str) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()
    for sentence in _split_sentences(text):
        sentence_start_parts: set[str] = set()
        sentence_start = re.match(r"^([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b", sentence)
        if sentence_start is not None:
            phrase = sentence_start.group(1)
            if phrase.split()[0].lower() not in _ENTITY_TOKEN_STOPWORDS:
                seen.add(phrase.lower())
                candidates.append(phrase)
                sentence_start_parts = {part.lower() for part in phrase.split()}
        words = cast(list[str], re.findall(r"[A-Za-z][A-Za-z'-]*", sentence))
        for index, word in enumerate(words):
            if index == 0 or not word[:1].isupper():
                continue
            normalized = word.lower()
            if normalized in sentence_start_parts:
                continue
            if normalized in _ENTITY_TOKEN_STOPWORDS or len(normalized) < 3:
                continue
            if normalized in seen:
                continue
            seen.add(normalized)
            candidates.append(word)
    return candidates


def _extract_entity_candidates_zh(text: str) -> list[str]:
    pattern = re.compile(r"[《〈\"“](?P<quoted>[\u4e00-\u9fff\u3400-\u4dbf]{2,8})[》〉\"”]")
    candidates: list[str] = []
    seen: set[str] = set()
    for match in pattern.finditer(text):
        candidate = match.group("quoted")
        if candidate in seen:
            continue
        seen.add(candidate)
        candidates.append(candidate)
    return candidates


def _extract_voiceability_entities(segment: JsonDict) -> list[str]:
    voiceability = segment.get("voiceability")
    if not isinstance(voiceability, dict):
        return []
    entities: list[str] = []
    seen: set[str] = set()
    hard_words = _as_str_list(cast(JsonDict, voiceability).get("hard_words"))
    notes = cast(JsonDict, voiceability).get("pronunciation_notes")
    for item in hard_words:
        if _contains_cjk(item) and item not in seen:
            seen.add(item)
            entities.append(item)
    if isinstance(notes, dict):
        for key in cast(dict[object, object], notes).keys():
            if isinstance(key, str) and _contains_cjk(key) and key not in seen:
                seen.add(key)
                entities.append(key)
    return entities


def _should_compare_sentence(sentence_a: str, sentence_b: str) -> bool:
    tokens_a = _normalize_tokens(sentence_a)
    tokens_b = _normalize_tokens(sentence_b)
    min_tokens = 8 if _contains_cjk(sentence_a) or _contains_cjk(sentence_b) else 6
    return len(tokens_a) >= min_tokens and len(tokens_b) >= min_tokens


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?。！？])\s*|\n+", text)
    return [part.strip() for part in parts if part.strip()]


def _jaccard_similarity(a: str, b: str) -> float:
    words_a = set(_normalize_tokens(a))
    words_b = set(_normalize_tokens(b))
    if not words_a and not words_b:
        return 1.0
    if not words_a or not words_b:
        return 0.0
    intersection = len(words_a.intersection(words_b))
    union = len(words_a.union(words_b))
    if union == 0:
        return 0.0
    return float(intersection) / float(union)


def _normalize_tokens(text: str) -> list[str]:
    words = cast(list[str], re.findall(r"[A-Za-z0-9']+", text.lower()))
    cjk_chars = cast(list[str], re.findall(r"[\u4e00-\u9fff\u3400-\u4dbf]", text))
    return [token for token in words + cjk_chars if token]


def _candidate_in_outline(candidate: str, allowed_outline_tokens: set[str], language: str) -> bool:
    if language == "zh":
        return candidate in allowed_outline_tokens
    parts = cast(list[str], re.findall(r"[A-Za-z][A-Za-z'-]{1,}", candidate.lower()))
    if not parts:
        return False
    return all(part in allowed_outline_tokens for part in parts)


def _extract_cjk_substrings(text: str) -> set[str]:
    sequences = cast(list[str], re.findall(r"[\u4e00-\u9fff\u3400-\u4dbf]{2,}", text))
    tokens: set[str] = set()
    for sequence in sequences:
        max_size = min(8, len(sequence))
        for size in range(2, max_size + 1):
            for index in range(0, len(sequence) - size + 1):
                tokens.add(sequence[index : index + size])
    return tokens


def _contains_cjk(text: str) -> bool:
    return re.search(r"[\u4e00-\u9fff\u3400-\u4dbf]", text) is not None


def _is_strictly_increasing(values: list[int]) -> bool:
    for idx in range(1, len(values)):
        if values[idx] <= values[idx - 1]:
            return False
    return True


def _check_passed(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    passed = cast(dict[str, object], value).get("passed")
    return isinstance(passed, bool) and passed


def _as_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in cast(list[object], value):
        if isinstance(item, str) and item.strip():
            items.append(item.strip())
    return items


def _as_int_list(value: object) -> list[int]:
    if not isinstance(value, list):
        return []
    items: list[int] = []
    for item in cast(list[object], value):
        if isinstance(item, int):
            items.append(item)
    return items


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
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
