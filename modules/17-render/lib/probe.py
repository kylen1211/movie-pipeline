from __future__ import annotations

import json
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

JsonDict = dict[str, object]


class ProbeError(RuntimeError):
    stderr: str

    def __init__(self, message: str, *, stderr: str = "") -> None:
        super().__init__(message)
        self.stderr = stderr


@dataclass(slots=True)
class MediaProbe:
    duration_sec: float
    width: int
    height: int
    video_codec: str | None
    audio_codec: str | None
    sample_rate: int | None
    channels: int | None


@dataclass(slots=True)
class ToolVersions:
    ffmpeg: str
    ffprobe: str
    hostname: str


def probe_media(path: Path) -> MediaProbe:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise ProbeError(
            f"ffprobe failed ({completed.returncode}) for {path}",
            stderr=completed.stderr.strip(),
        )

    try:
        payload = cast(object, json.loads(completed.stdout))
    except json.JSONDecodeError as exc:
        raise ProbeError(
            f"ffprobe output is not valid JSON: {exc}", stderr=completed.stderr
        ) from exc

    if not isinstance(payload, dict):
        raise ProbeError("ffprobe output must be a JSON object", stderr=completed.stderr)

    data = cast(JsonDict, payload)
    format_data = _as_dict(data.get("format"))
    streams = _as_list(data.get("streams"))

    video_stream = _first_stream(streams, codec_type="video")
    audio_stream = _first_stream(streams, codec_type="audio")

    duration_sec = _read_float(format_data.get("duration"))
    if duration_sec <= 0:
        duration_sec = _read_float(video_stream.get("duration"))
    if duration_sec <= 0:
        duration_sec = _read_float(audio_stream.get("duration"))

    return MediaProbe(
        duration_sec=duration_sec,
        width=_read_int(video_stream.get("width")),
        height=_read_int(video_stream.get("height")),
        video_codec=_read_str(video_stream.get("codec_name")),
        audio_codec=_read_str(audio_stream.get("codec_name")),
        sample_rate=_read_optional_int(audio_stream.get("sample_rate")),
        channels=_read_optional_int(audio_stream.get("channels")),
    )


def read_tool_versions() -> ToolVersions:
    return ToolVersions(
        ffmpeg=_tool_version("ffmpeg"),
        ffprobe=_tool_version("ffprobe"),
        hostname=socket.gethostname(),
    )


def _tool_version(tool: str) -> str:
    completed = subprocess.run([tool, "-version"], capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        return "unknown"
    first = completed.stdout.splitlines()[0] if completed.stdout else ""
    return first.strip() or "unknown"


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


def _as_list(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    result: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


def _first_stream(streams: list[JsonDict], *, codec_type: str) -> JsonDict:
    for stream in streams:
        if _read_str(stream.get("codec_type")) == codec_type:
            return stream
    return {}


def _read_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _read_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0


def _read_int(value: object) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return 0
    return 0


def _read_optional_int(value: object) -> int | None:
    parsed = _read_int(value)
    if parsed == 0 and value not in {0, "0", 0.0}:
        return None
    return parsed
