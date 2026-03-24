from __future__ import annotations

# Author: Jimi

import argparse
import importlib
import json
import logging
import math
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TypedDict, cast


EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_UNRECOVERABLE = 30

LOG = logging.getLogger("stage2_worker")
_MAX_WORD_DURATION_SEC = 2.5
_MAX_SEGMENT_DURATION_SEC = 24.0
_MIN_LONG_SEGMENT_WORDS_PER_SEC = 0.3


class WordItem(TypedDict):
    word: str
    start: float
    end: float
    confidence: float


class SegmentItem(TypedDict):
    start_sec: float
    end_sec: float
    text: str
    confidence: float
    words: list[WordItem]


class TranscriptPayload(TypedDict):
    version: str
    source_hash: str
    model: str
    language: str
    segments: list[SegmentItem]


@dataclass(frozen=True)
class WorkerArgs:
    input_audio: str
    output_dir: str
    source_hash: str
    model: str
    language: str | None
    subtitle_path: str | None


class WordLike(Protocol):
    word: str
    start: float | None
    end: float | None
    probability: float | None


class SegmentLike(Protocol):
    start: float
    end: float
    text: str
    avg_logprob: float | None
    words: list[WordLike] | None


class InfoLike(Protocol):
    language: str | None


class WhisperModelLike(Protocol):
    def transcribe(
        self,
        audio: str,
        *,
        word_timestamps: bool,
        language: str | None,
    ) -> tuple[Iterable[SegmentLike], InfoLike]: ...


@dataclass
class ArgNamespace(argparse.Namespace):
    input_audio: str = ""
    output_dir: str = ""
    source_hash: str = ""
    model: str = "medium"
    language: str | None = None
    subtitle_path: str | None = None


def _round3(value: float) -> float:
    return round(float(value), 3)


def _parse_srt_time(s: str) -> float:
    match = re.fullmatch(r"(\d{2}):(\d{2}):(\d{2}),(\d{3})", s.strip())
    if not match:
        raise ValueError(f"Invalid SRT timestamp: {s!r}")
    hours, minutes, seconds, millis = (int(part) for part in match.groups())
    total = hours * 3600 + minutes * 60 + seconds + millis / 1000.0
    return _round3(total)


def _parse_ass_time(s: str) -> float:
    match = re.fullmatch(r"(\d+):(\d{2}):(\d{2})\.(\d{2})", s.strip())
    if not match:
        raise ValueError(f"Invalid ASS timestamp: {s!r}")
    hours, minutes, seconds, centis = (int(part) for part in match.groups())
    total = hours * 3600 + minutes * 60 + seconds + centis / 100.0
    return _round3(total)


def _strip_ass_tags(text: str) -> str:
    cleaned = re.sub(r"\{[^}]*\}", "", text)
    cleaned = cleaned.replace("\\N", " ").replace("\\n", " ").strip()
    return re.sub(r"\s+", " ", cleaned)


def _normalize_lang(language: str | None) -> str | None:
    if language is None:
        return None
    normalized = language.strip().lower()
    if normalized in {"", "none", "null", "auto"}:
        return None
    return normalized


def _parse_srt_segments(content: str) -> list[SegmentItem]:
    pattern = re.compile(
        r"(?ms)^\s*\d+\s*\n(?P<start>\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(?P<end>\d{2}:\d{2}:\d{2},\d{3})[^\n]*\n(?P<text>.*?)(?=\n{2,}|\Z)"
    )
    segments: list[SegmentItem] = []
    for match in pattern.finditer(content):
        text = " ".join(line.strip() for line in match.group("text").splitlines()).strip()
        if not text:
            continue
        start_sec = _parse_srt_time(match.group("start"))
        end_sec = _parse_srt_time(match.group("end"))
        segments.append(
            {
                "start_sec": start_sec,
                "end_sec": end_sec,
                "text": text,
                "confidence": 1.0,
                "words": [],
            }
        )
    if not segments:
        raise ValueError("No valid SRT segments found")
    return segments


def _parse_ass_segments(content: str) -> list[SegmentItem]:
    lines = content.splitlines()
    in_events = False
    segments: list[SegmentItem] = []

    for raw_line in lines:
        line = raw_line.strip()
        if not in_events:
            if line.lower() == "[events]":
                in_events = True
            continue

        if not line or line.startswith(";"):
            continue

        if line.startswith("[") and line.endswith("]"):
            break

        if not line.lower().startswith("dialogue:"):
            continue

        payload = line.split(":", 1)[1].strip()
        parts = payload.split(",", 9)
        if len(parts) < 10:
            raise ValueError(f"Invalid ASS dialogue line: {line!r}")

        start_sec = _parse_ass_time(parts[1])
        end_sec = _parse_ass_time(parts[2])
        text = _strip_ass_tags(parts[9])
        if not text:
            continue

        segments.append(
            {
                "start_sec": start_sec,
                "end_sec": end_sec,
                "text": text,
                "confidence": 1.0,
                "words": [],
            }
        )

    if not in_events:
        raise ValueError("ASS file missing [Events] section")
    if not segments:
        raise ValueError("No valid ASS Dialogue segments found")
    return segments


def _build_subtitle_transcript(args: WorkerArgs) -> TranscriptPayload:
    subtitle_path_value = args.subtitle_path
    if subtitle_path_value is None:
        raise ValueError("subtitle_path is required for subtitle import")
    subtitle_path = Path(subtitle_path_value)
    if not subtitle_path.exists():
        raise FileNotFoundError(str(subtitle_path))

    content = subtitle_path.read_text(encoding="utf-8")
    ext = subtitle_path.suffix.lower()
    if ext == ".srt":
        segments = _parse_srt_segments(content)
    elif ext == ".ass":
        segments = _parse_ass_segments(content)
    else:
        raise ValueError(f"Unsupported subtitle format: {ext}")

    return {
        "version": "0.1",
        "source_hash": args.source_hash,
        "model": "subtitle_import",
        "language": _normalize_lang(args.language) or "und",
        "segments": segments,
    }


def _segment_confidence(avg_log_prob: float | None) -> float:
    if avg_log_prob is None:
        return 0.0
    value = math.exp(avg_log_prob)
    return _round3(max(0.0, min(1.0, value)))


def _word_confidence(word_obj: WordLike) -> float:
    prob = word_obj.probability
    if prob is None:
        return 0.0
    return _round3(max(0.0, min(1.0, prob)))


def _load_whisper_constructor() -> Callable[..., WhisperModelLike]:
    try:
        module = importlib.import_module("faster_whisper")
    except Exception:
        LOG.exception("NOTE_ASR_MODEL_LOAD_FAILED: import faster-whisper failed")
        raise RuntimeError("NOTE_ASR_MODEL_LOAD_FAILED")

    model_ctor_obj = cast(object, getattr(module, "WhisperModel", None))
    if model_ctor_obj is None or not callable(model_ctor_obj):
        LOG.error("NOTE_ASR_MODEL_LOAD_FAILED: WhisperModel constructor missing")
        raise RuntimeError("NOTE_ASR_MODEL_LOAD_FAILED")
    return cast(Callable[..., WhisperModelLike], model_ctor_obj)


def _build_asr_transcript(args: WorkerArgs) -> TranscriptPayload:
    model_ctor = _load_whisper_constructor()

    try:
        model = model_ctor(args.model, device="auto", compute_type="auto")
    except Exception:
        LOG.exception("NOTE_ASR_MODEL_LOAD_FAILED: model initialization failed")
        raise RuntimeError("NOTE_ASR_MODEL_LOAD_FAILED")

    language = _normalize_lang(args.language)

    try:
        segments_iter, info = model.transcribe(
            args.input_audio,
            word_timestamps=True,
            language=language,
        )
    except Exception:
        LOG.exception("NOTE_ASR_PARTIAL_FAILED: transcription failed")
        raise RuntimeError("NOTE_ASR_PARTIAL_FAILED")

    segments: list[SegmentItem] = []
    for segment in segments_iter:
        words: list[WordItem] = []
        if segment.words is not None:
            for word in segment.words:
                if word.start is None or word.end is None:
                    continue
                start_sec = _round3(word.start)
                end_sec = _round3(word.end)
                if end_sec <= start_sec or (end_sec - start_sec) > _MAX_WORD_DURATION_SEC:
                    continue
                words.append(
                    {
                        "word": word.word.strip(),
                        "start": start_sec,
                        "end": end_sec,
                        "confidence": _word_confidence(word),
                    }
                )

        segments.append(
            {
                "start_sec": _round3(segment.start),
                "end_sec": _round3(segment.end),
                "text": segment.text.strip(),
                "confidence": _segment_confidence(segment.avg_logprob),
                "words": words,
            }
        )

    sanitized_segments = _sanitize_segments(segments)

    return {
        "version": "0.1",
        "source_hash": args.source_hash,
        "model": args.model,
        "language": info.language or language or "und",
        "segments": sanitized_segments,
    }


def _sanitize_segments(segments: list[SegmentItem]) -> list[SegmentItem]:
    cleaned: list[SegmentItem] = []
    for segment in segments:
        text = segment.get("text", "").strip()
        if not text:
            continue

        words = [word for word in segment.get("words", []) if _is_valid_word_span(word)]
        if words:
            start_sec = min(word["start"] for word in words)
            end_sec = max(word["end"] for word in words)
        else:
            start_sec = _round3(segment.get("start_sec", 0.0))
            end_sec = _round3(segment.get("end_sec", 0.0))

        duration_sec = max(0.0, end_sec - start_sec)
        if duration_sec <= 0.0:
            continue

        token_count = len(re.findall(r"[A-Za-z']+", text))
        words_per_sec = token_count / duration_sec if duration_sec > 0.0 else 0.0
        if (
            duration_sec > _MAX_SEGMENT_DURATION_SEC
            and words_per_sec < _MIN_LONG_SEGMENT_WORDS_PER_SEC
        ):
            continue

        cleaned.append(
            {
                "start_sec": _round3(start_sec),
                "end_sec": _round3(end_sec),
                "text": text,
                "confidence": _round3(float(segment.get("confidence", 0.0))),
                "words": words,
            }
        )

    cleaned.sort(key=lambda item: item["start_sec"])
    return cleaned


def _is_valid_word_span(word: WordItem) -> bool:
    start_sec = _round3(word.get("start", 0.0))
    end_sec = _round3(word.get("end", 0.0))
    return end_sec > start_sec and (end_sec - start_sec) <= _MAX_WORD_DURATION_SEC


def _write_output(output_dir: str, payload: TranscriptPayload) -> None:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "asr_transcript.json"
    _ = out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_args() -> WorkerArgs:
    parser = argparse.ArgumentParser(description="Stage 2 ASR/subtitle worker")
    _ = parser.add_argument("--input-audio", required=True, help="Input audio file path")
    _ = parser.add_argument("--output-dir", required=True, help="Output directory")
    _ = parser.add_argument("--source-hash", required=True, help="Source hash for traceability")
    _ = parser.add_argument("--model", default="medium", help="faster-whisper model name")
    _ = parser.add_argument(
        "--language", default=None, help="Language code; null/none/auto means detect"
    )
    _ = parser.add_argument(
        "--subtitle-path", default=None, help="Optional subtitle path (.srt or .ass)"
    )
    namespace = parser.parse_args(namespace=ArgNamespace())
    return WorkerArgs(
        input_audio=namespace.input_audio,
        output_dir=namespace.output_dir,
        source_hash=namespace.source_hash,
        model=namespace.model,
        language=namespace.language,
        subtitle_path=namespace.subtitle_path,
    )


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = parse_args()

    try:
        if args.subtitle_path:
            try:
                payload = _build_subtitle_transcript(args)
            except FileNotFoundError:
                LOG.error("Subtitle file not found: %s", args.subtitle_path)
                return EXIT_UNRECOVERABLE
            except Exception:
                LOG.exception("Subtitle parse failed")
                return EXIT_UNRECOVERABLE
        else:
            try:
                payload = _build_asr_transcript(args)
            except RuntimeError as exc:
                if str(exc) == "NOTE_ASR_MODEL_LOAD_FAILED":
                    return EXIT_RETRYABLE
                if str(exc) == "NOTE_ASR_PARTIAL_FAILED":
                    return EXIT_RETRYABLE
                LOG.exception("Unknown ASR runtime error")
                return EXIT_RETRYABLE

        _write_output(args.output_dir, payload)
        return EXIT_SUCCESS
    except Exception:
        LOG.exception("Unhandled unrecoverable error in stage2_worker")
        return EXIT_UNRECOVERABLE


if __name__ == "__main__":
    raise SystemExit(main())
