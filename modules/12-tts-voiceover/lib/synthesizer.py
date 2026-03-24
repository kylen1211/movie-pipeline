from __future__ import annotations

import importlib
import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import cast, override

WordBoundary = dict[str, object]


class SynthesizerBase(ABC):
    @abstractmethod
    async def synthesize(
        self, text: str, voice: str, rate: str, pitch: str, volume: str
    ) -> tuple[bytes, list[WordBoundary]]:
        raise NotImplementedError


class EdgeTTSSynthesizer(SynthesizerBase):
    @override
    async def synthesize(
        self, text: str, voice: str, rate: str, pitch: str, volume: str
    ) -> tuple[bytes, list[WordBoundary]]:
        edge_tts = importlib.import_module("edge_tts")
        communicate_ctor = cast(Callable[..., object], getattr(edge_tts, "Communicate"))
        communicate = communicate_ctor(
            text,
            voice=voice,
            rate=rate,
            pitch=pitch,
            volume=volume,
            boundary="WordBoundary",
        )
        stream_method = cast(Callable[[], AsyncIterator[object]], getattr(communicate, "stream"))

        audio_chunks: list[bytes] = []
        boundaries: list[WordBoundary] = []

        async for chunk_raw in stream_method():
            if not isinstance(chunk_raw, dict):
                continue
            chunk = cast(dict[str, object], chunk_raw)
            chunk_type = chunk.get("type")

            if chunk_type == "audio":
                data = chunk.get("data")
                if isinstance(data, bytes):
                    audio_chunks.append(data)
                elif isinstance(data, bytearray):
                    audio_chunks.append(bytes(data))
                continue

            if chunk_type != "WordBoundary":
                continue

            text_raw = chunk.get("text")
            offset_raw = chunk.get("offset")
            duration_raw = chunk.get("duration")
            if not isinstance(text_raw, str):
                continue

            offset_ticks = _as_float(offset_raw, default=0.0)
            duration_ticks = _as_float(duration_raw, default=0.0)
            boundaries.append(
                {
                    "type": chunk_type,
                    "text": text_raw,
                    "offset_ms": round(offset_ticks / 10000.0, 3),
                    "duration_ms": round(duration_ticks / 10000.0, 3),
                }
            )

        return b"".join(audio_chunks), boundaries


class DummySynthesizer(SynthesizerBase):
    @override
    async def synthesize(
        self, text: str, voice: str, rate: str, pitch: str, volume: str
    ) -> tuple[bytes, list[WordBoundary]]:
        _ = text
        _ = voice
        _ = rate
        _ = pitch
        _ = volume
        return b"", []


class FailingSynthesizer(SynthesizerBase):
    """Always raises ConnectionError to simulate network failure.
    Used by voice="fail-test" for error handling verification."""

    @override
    async def synthesize(
        self, text: str, voice: str, rate: str, pitch: str, volume: str
    ) -> tuple[bytes, list[WordBoundary]]:
        raise ConnectionError("Simulated Edge-TTS network failure (fail-test mode)")


class PartialFailingSynthesizer(SynthesizerBase):
    """Fails on odd-indexed calls (1st, 3rd, ...), succeeds on even-indexed.
    Used by voice="fail-partial" for partial failure verification."""

    def __init__(self) -> None:
        self._call_count = 0

    @override
    async def synthesize(
        self, text: str, voice: str, rate: str, pitch: str, volume: str
    ) -> tuple[bytes, list[WordBoundary]]:
        self._call_count += 1
        if self._call_count % 2 == 1:
            raise ConnectionError(
                f"Simulated Edge-TTS network failure (fail-partial, call #{self._call_count})"
            )
        return b"", []


_TEST_VOICES = {"dummy", "fail-test", "fail-partial"}


def create_synthesizer(voice: str) -> SynthesizerBase:
    if voice == "dummy":
        return DummySynthesizer()
    if voice == "fail-test":
        return FailingSynthesizer()
    if voice == "fail-partial":
        return PartialFailingSynthesizer()
    return EdgeTTSSynthesizer()


def is_test_voice(voice: str) -> bool:
    return voice in _TEST_VOICES


async def list_available_voices(*, timeout_sec: float = 10.0) -> list[str]:
    edge_tts = importlib.import_module("edge_tts")
    list_voices_fn = cast(Callable[[], Awaitable[list[object]]], getattr(edge_tts, "list_voices"))
    voices_raw = await asyncio.wait_for(list_voices_fn(), timeout=timeout_sec)
    voices: list[str] = []
    for item in voices_raw:
        if not isinstance(item, dict):
            continue
        item_dict = cast(dict[str, object], item)
        name = item_dict.get("ShortName")
        if isinstance(name, str) and name:
            voices.append(name)
    return voices


def _as_float(value: object, *, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default
