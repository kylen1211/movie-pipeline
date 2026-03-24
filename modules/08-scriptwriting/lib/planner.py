from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from typing import cast

JsonDict = dict[str, object]

LANGUAGE_RATE_DEFAULTS: dict[str, int] = {
    "en": 150,
    "zh": 250,
}


@dataclass(frozen=True)
class GenerationParams:
    target_words: int
    segment_count: int
    segment_plan: list[JsonDict]


def compute_generation_params(
    params: JsonDict, beat_sheet: object | None = None
) -> GenerationParams:
    target_duration_min = _as_float(params.get("target_duration_min"), default=8.0)
    language = _as_str(params.get("language"), default="en")
    default_rate = LANGUAGE_RATE_DEFAULTS.get(language, 150)
    target_wpm = _as_int(params.get("target_wpm"), default=default_rate)
    segment_target_words = _as_int(params.get("segment_target_words"), default=200)

    target_words = max(1, int(round(target_duration_min * float(target_wpm))))
    segment_plan = _build_segment_plan(
        target_words=target_words,
        segment_target_words=segment_target_words,
        beat_sheet=beat_sheet,
    )
    segment_count = len(segment_plan)

    return GenerationParams(
        target_words=target_words,
        segment_count=segment_count,
        segment_plan=segment_plan,
    )


def compute_params_hash(params: JsonDict, segment_plan: list[JsonDict]) -> str:
    payload: JsonDict = {
        "temperature": _as_float(params.get("temperature"), default=0.7),
        "max_tokens": _as_int(params.get("max_tokens"), default=2000),
        "target_duration_min": _as_float(params.get("target_duration_min"), default=8.0),
        "target_wpm": _as_int(params.get("target_wpm"), default=150),
        "segment_target_words": _as_int(params.get("segment_target_words"), default=200),
        "max_sentence_words": _as_int(params.get("max_sentence_words"), default=25),
        "tone": _as_str(params.get("tone"), default="engaging_informative"),
        "cliche_blacklist": _as_str_list(params.get("cliche_blacklist")),
        "segment_plan": segment_plan,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    digest = hashlib.sha256(encoded).hexdigest()
    return f"sha256:{digest}"


def build_previous_summary(completed_segments: list[JsonDict]) -> str:
    lines: list[str] = []
    for segment in completed_segments:
        text = _as_str(segment.get("text"), default="").strip()
        if not text:
            continue
        sentences = _split_sentences(text)
        summary = " ".join(sentences[:2]).strip()
        if not summary:
            summary = " ".join(text.split()[:50]).strip()
        if len(summary.split()) > 50:
            summary = " ".join(summary.split()[:50]).strip()
        index = _as_int(segment.get("index"), default=0)
        section = _as_str(segment.get("section"), default="development")
        lines.append(f"Segment {index} ({section}): {summary}")
    return "\n".join(lines)


def _build_section_assignments(segment_count: int) -> list[str]:
    if segment_count <= 1:
        return ["opening"]
    if segment_count == 2:
        return ["opening", "closing"]
    if segment_count < 5:
        middle_count = segment_count - 2
        return ["opening"] + (["development"] * middle_count) + ["closing"]

    middle_count = segment_count - 2
    targets = [
        ("development", middle_count * 0.4),
        ("climax", middle_count * 0.2),
        ("resolution", middle_count * 0.2),
    ]
    allocated: dict[str, int] = {}
    remainders: list[tuple[float, str]] = []
    consumed = 0
    for name, value in targets:
        base = int(math.floor(value))
        allocated[name] = base
        consumed += base
        remainders.append((value - float(base), name))

    remaining = middle_count - consumed
    for _, name in sorted(remainders, key=lambda item: item[0], reverse=True):
        if remaining <= 0:
            break
        allocated[name] += 1
        remaining -= 1

    while remaining > 0:
        allocated["development"] += 1
        remaining -= 1

    middle_sections: list[str] = []
    middle_sections.extend(["development"] * allocated.get("development", 0))
    middle_sections.extend(["climax"] * allocated.get("climax", 0))
    middle_sections.extend(["resolution"] * allocated.get("resolution", 0))
    if len(middle_sections) < middle_count:
        middle_sections.extend(["development"] * (middle_count - len(middle_sections)))
    return ["opening"] + middle_sections[:middle_count] + ["closing"]


def _build_segment_plan(
    *,
    target_words: int,
    segment_target_words: int,
    beat_sheet: object | None,
) -> list[JsonDict]:
    chapter_plan = _build_plan_from_beat_sheet(target_words=target_words, beat_sheet=beat_sheet)
    if chapter_plan:
        return chapter_plan

    divisor = max(1, segment_target_words)
    segment_count = max(1, int(math.ceil(target_words / float(divisor))))
    section_types = _build_section_assignments(segment_count)
    per_segment_words = _distribute_words(target_words=target_words, segment_count=segment_count)

    segment_plan: list[JsonDict] = []
    for index, section in enumerate(section_types):
        segment_plan.append(
            {
                "index": index,
                "id": f"seg_{index:03d}",
                "section": section,
                "section_description": _section_description(section),
                "target_words": per_segment_words[index],
            }
        )
    return segment_plan


def _build_plan_from_beat_sheet(*, target_words: int, beat_sheet: object | None) -> list[JsonDict]:
    if not isinstance(beat_sheet, dict):
        return []
    beat_sheet_dict = cast(JsonDict, beat_sheet)
    chapters = beat_sheet_dict.get("chapters")
    if not isinstance(chapters, list):
        return []

    normalized_chapters: list[JsonDict] = []
    weights: list[float] = []
    for item in cast(list[object], chapters):
        if not isinstance(item, dict):
            continue
        chapter = cast(JsonDict, item)
        section = _infer_section(chapter)
        weight = _chapter_weight(chapter)
        normalized_chapters.append(chapter)
        weights.append(weight)
        chapter["section"] = section

    if not normalized_chapters:
        return []

    word_plan = _distribute_weighted_words(target_words=target_words, weights=weights)
    segment_plan: list[JsonDict] = []
    for index, chapter in enumerate(normalized_chapters):
        section = _infer_section(chapter)
        segment_plan.append(
            {
                "index": index,
                "id": f"seg_{index:03d}",
                "section": section,
                "section_description": _section_description(section),
                "target_words": word_plan[index],
                "chapter_id": _as_str(chapter.get("chapter_id"), default=f"ch_{index + 1:03d}"),
                "chapter_label": _as_str(chapter.get("chapter_label"), default=""),
                "segment_goal": _as_str(chapter.get("segment_goal"), default=""),
                "sequence_id_range": _as_str_list(chapter.get("sequence_id_range")),
                "time_range": _normalize_time_range(chapter.get("time_range")),
                "beat_marker_refs": _as_str_list(chapter.get("beat_marker_refs")),
                "literal_required_windows": _normalize_time_windows(
                    chapter.get("literal_required_windows")
                ),
                "bridge_required_markers": _as_str_list(chapter.get("bridge_required_markers")),
                "closure_mode": _as_str(chapter.get("closure_mode"), default=""),
            }
        )
    return segment_plan


def _distribute_words(*, target_words: int, segment_count: int) -> list[int]:
    base = target_words // segment_count
    remainder = target_words % segment_count
    words: list[int] = []
    for idx in range(segment_count):
        extra = 1 if idx < remainder else 0
        words.append(base + extra)
    return words


def _distribute_weighted_words(*, target_words: int, weights: list[float]) -> list[int]:
    if not weights:
        return []
    safe_weights = [max(0.0, weight) for weight in weights]
    total_weight = sum(safe_weights)
    if total_weight <= 0.0:
        return _distribute_words(target_words=target_words, segment_count=len(weights))

    raw_allocations = [(float(target_words) * weight) / total_weight for weight in safe_weights]
    base_allocations = [max(1, int(math.floor(value))) for value in raw_allocations]
    allocated = sum(base_allocations)

    if allocated > target_words:
        overflow = allocated - target_words
        for index, _ in sorted(enumerate(base_allocations), key=lambda item: item[1], reverse=True):
            if overflow <= 0:
                break
            if base_allocations[index] <= 1:
                continue
            base_allocations[index] -= 1
            overflow -= 1
    elif allocated < target_words:
        remainders = [value - float(base) for value, base in zip(raw_allocations, base_allocations)]
        remaining = target_words - allocated
        for index, _ in sorted(enumerate(remainders), key=lambda item: item[1], reverse=True):
            if remaining <= 0:
                break
            base_allocations[index] += 1
            remaining -= 1

    return base_allocations


def _chapter_weight(chapter: JsonDict) -> float:
    target = _as_int(chapter.get("target_words"), default=0)
    if target > 0:
        return math.log1p(float(target))
    duration = _as_float(chapter.get("target_duration_sec"), default=0.0)
    if duration > 0.0:
        return math.log1p(duration)
    return 1.0


def _infer_section(chapter: JsonDict) -> str:
    raw_section = _as_str(chapter.get("section"), default="").strip().lower()
    if raw_section and raw_section != "development":
        normalized = _normalize_section(raw_section)
        if normalized != "development":
            return normalized

    label = _as_str(chapter.get("chapter_label"), default="").lower()
    goal = _as_str(chapter.get("segment_goal"), default="").lower()
    refs = {ref.lower() for ref in _as_str_list(chapter.get("beat_marker_refs"))}
    combined = " ".join(part for part in [label, goal] if part)
    if "opening" in combined or "setup" in combined or "hook" in refs:
        return "opening"
    if "climax" in combined:
        return "climax"
    if "resolution" in combined or "aftermath" in combined or "close" in refs:
        return "resolution"
    if "closing" in combined or "ending" in combined:
        return "closing"
    if raw_section == "development":
        return "development"
    return "development"


def _normalize_section(section: str) -> str:
    if section in {"opening", "development", "climax", "resolution", "closing"}:
        return section
    aliases = {
        "setup": "opening",
        "hook": "opening",
        "escalation": "development",
        "confrontation": "climax",
        "reveal": "climax",
        "aftermath": "resolution",
    }
    return aliases.get(section, "development")


def _normalize_time_range(value: object) -> JsonDict | None:
    if not isinstance(value, dict):
        return None
    raw = cast(JsonDict, value)
    start = _as_float(raw.get("start"), default=0.0)
    end = _as_float(raw.get("end"), default=0.0)
    if end <= start:
        return None
    return {"start": round(start, 3), "end": round(end, 3)}


def _normalize_time_windows(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    result: list[JsonDict] = []
    for item in cast(list[object], value):
        normalized = _normalize_time_range(item)
        if normalized is not None:
            result.append(normalized)
    return result


def _section_description(section: str) -> str:
    descriptions = {
        "opening": "Hook the audience and establish context",
        "development": "Build narrative momentum with key events",
        "climax": "Deliver peak tension and turning points",
        "resolution": "Show consequences and emotional release",
        "closing": "Conclude with takeaway and lingering impact",
    }
    return descriptions.get(section, "Build the commentary narrative")


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [part.strip() for part in parts if part.strip()]


def _as_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in cast(list[object], value):
        if isinstance(item, str) and item.strip():
            items.append(item.strip())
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


def _as_float(value: object, *, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default
