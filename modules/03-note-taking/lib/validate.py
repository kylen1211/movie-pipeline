from __future__ import annotations

# Author: Jimi

from pathlib import Path
import re

JsonDict = dict[str, object]

_VALID_TIERS = {"retryable", "degradable", "unrecoverable"}
_MAX_WORD_DURATION_SEC = 2.5
_MAX_SEGMENT_DURATION_SEC = 24.0
_MIN_LONG_SEGMENT_WORDS_PER_SEC = 0.3


class NoteValidationError(Exception):
    code: str
    tier: str
    message: str
    details: JsonDict

    def __init__(
        self,
        *,
        code: str,
        tier: str,
        message: str,
        details: JsonDict | None = None,
    ) -> None:
        if tier not in _VALID_TIERS:
            raise ValueError(f"Invalid tier: {tier}")
        super().__init__(message)
        self.code = code
        self.tier = tier
        self.message = message
        self.details = details or {}


def validate_shot_count(shot_count: int, proxy_duration_sec: float) -> None:
    duration_min = proxy_duration_sec / 60
    shot_count_min = duration_min * 2
    shot_count_max = duration_min * 120
    if shot_count < shot_count_min or shot_count > shot_count_max:
        raise NoteValidationError(
            code="NOTE_SHOT_QC_FAILED",
            tier="unrecoverable",
            message="Shot count out of expected range.",
            details={
                "shot_count": shot_count,
                "shot_count_min": shot_count_min,
                "shot_count_max": shot_count_max,
                "proxy_duration_sec": proxy_duration_sec,
            },
        )


def validate_keyframes(shots: list[JsonDict], output_dir: Path) -> None:
    missing_paths: list[str] = []
    for shot in shots:
        keyframe_path = shot.get("keyframe_path")
        if isinstance(keyframe_path, str) and keyframe_path:
            full_path = output_dir / keyframe_path
            if not full_path.exists():
                missing_paths.append(keyframe_path)
        else:
            missing_paths.append(str(keyframe_path))

    if missing_paths:
        raise NoteValidationError(
            code="NOTE_KEYFRAME_MISSING",
            tier="unrecoverable",
            message="One or more keyframe files are missing.",
            details={"missing_paths": missing_paths},
        )


def validate_asr_coverage(
    asr_coverage_ratio: float,
    has_subtitle: bool,
    *,
    min_coverage: float = 0.15,
    pass_coverage: float = 0.3,
) -> str:
    # Author: Jimi
    if asr_coverage_ratio >= pass_coverage:
        return "pass"
    if asr_coverage_ratio < 0.01 and not has_subtitle:
        raise NoteValidationError(
            code="NOTE_ASR_COVERAGE_LOW",
            tier="unrecoverable",
            message="ASR coverage near zero without subtitle fallback — input may be invalid.",
            details={"asr_coverage_ratio": asr_coverage_ratio, "has_subtitle": has_subtitle},
        )
    if asr_coverage_ratio >= min_coverage or has_subtitle:
        return "degradable"
    return "degradable"


def validate_sequence_count(sequence_count: int, shot_count: int) -> None:
    if sequence_count > shot_count:
        raise NoteValidationError(
            code="NOTE_MERGE_LOGIC_ERROR",
            tier="unrecoverable",
            message="Sequence count cannot exceed shot count.",
            details={"sequence_count": sequence_count, "shot_count": shot_count},
        )


def compute_asr_coverage_ratio(segments: list[JsonDict], proxy_duration_sec: float) -> float:
    spans: list[tuple[float, float]] = []
    for seg in segments:
        span = _effective_asr_span(seg)
        if span is not None:
            spans.append(span)

    if not spans or proxy_duration_sec <= 0:
        return 0.0

    spans.sort(key=lambda item: item[0])
    merged: list[list[float]] = []
    for start_sec, end_sec in spans:
        if not merged or start_sec > merged[-1][1]:
            merged.append([start_sec, end_sec])
            continue
        merged[-1][1] = max(merged[-1][1], end_sec)

    asr_covered_sec = sum(end_sec - start_sec for start_sec, end_sec in merged)
    return asr_covered_sec / proxy_duration_sec if proxy_duration_sec > 0 else 0.0


def _effective_asr_span(segment: JsonDict) -> tuple[float, float] | None:
    words = segment.get("words")
    if isinstance(words, list):
        word_spans = [
            (_to_float(word.get("start")), _to_float(word.get("end")))
            for word in words
            if isinstance(word, dict)
            and _to_float(word.get("end")) > _to_float(word.get("start"))
            and (_to_float(word.get("end")) - _to_float(word.get("start")))
            <= _MAX_WORD_DURATION_SEC
        ]
        if word_spans:
            start_sec = min(start for start, _ in word_spans)
            end_sec = max(end for _, end in word_spans)
        else:
            start_sec = _to_float(segment.get("start_sec", 0.0))
            end_sec = _to_float(segment.get("end_sec", 0.0))
    else:
        start_sec = _to_float(segment.get("start_sec", 0.0))
        end_sec = _to_float(segment.get("end_sec", 0.0))

    duration_sec = max(0.0, end_sec - start_sec)
    if duration_sec <= 0.0:
        return None

    token_count = len(re.findall(r"[A-Za-z']+", str(segment.get("text", "")).strip()))
    words_per_sec = token_count / duration_sec if duration_sec > 0.0 else 0.0
    if duration_sec > _MAX_SEGMENT_DURATION_SEC and words_per_sec < _MIN_LONG_SEGMENT_WORDS_PER_SEC:
        return None

    return (start_sec, end_sec)


def _to_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0
