from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

JsonDict = dict[str, object]

_HDR_TRANSFER = {"smpte2084", "arib-std-b67"}


class ProbeError(RuntimeError):
    pass


@dataclass(slots=True)
class AudioTrackInfo:
    index: int  # Global stream index from FFprobe
    audio_index: int  # Audio-only index (0-based, for -map 0:a:N)
    codec: str | None
    language: str | None
    channels: int
    sample_rate: int | None
    is_default: bool
    is_commentary: bool


@dataclass(slots=True)
class VideoInfo:
    codec: str | None
    width: int
    height: int
    fps: float
    fps_mode: str
    color_space: str | None
    color_primaries: str | None
    color_transfer: str | None
    bit_depth: int
    hdr: bool
    hdr_format: str | None
    vfr_source: bool


@dataclass(slots=True)
class SourceProbeInfo:
    container: str | None
    duration_sec: float
    file_size_bytes: int
    video: VideoInfo
    audio_tracks: list[AudioTrackInfo]


def probe_media(input_path: Path) -> JsonDict:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(input_path),
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        raise ProbeError(f"ffprobe failed ({completed.returncode}): {stderr}")
    try:
        parsed = cast(object, json.loads(completed.stdout))
    except json.JSONDecodeError as exc:
        raise ProbeError(f"ffprobe output is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ProbeError("ffprobe output must be a JSON object")
    return cast(JsonDict, parsed)


def parse_probe(raw: JsonDict) -> SourceProbeInfo:
    format_data = _as_dict(raw.get("format"))
    streams = _as_list(raw.get("streams"))

    video_stream = _pick_video_stream(streams)
    if video_stream is None:
        raise ProbeError("No video stream found in source file")

    video_info = _parse_video_info(video_stream)
    audio_tracks = [
        _parse_audio_track(stream, audio_idx)
        for audio_idx, stream in enumerate(s for s in streams if _is_audio_stream(s))
    ]

    return SourceProbeInfo(
        container=_read_str(format_data.get("format_name")),
        duration_sec=_read_float(format_data.get("duration")),
        file_size_bytes=_read_int(format_data.get("size")),
        video=video_info,
        audio_tracks=audio_tracks,
    )


def select_audio_track(tracks: list[AudioTrackInfo]) -> tuple[int | None, str, bool]:
    if not tracks:
        return None, "no audio stream", False

    non_commentary = [track for track in tracks if not track.is_commentary]
    defaults = [track for track in non_commentary if track.is_default]
    if defaults:
        selected = min(defaults, key=lambda item: item.index)
        return selected.audio_index, "default disposition, non-commentary", False

    if non_commentary:
        selected = max(non_commentary, key=lambda item: (item.channels, -item.index))
        return selected.audio_index, "most channels among non-commentary tracks", False

    selected = min(tracks, key=lambda item: item.index)
    return selected.audio_index, "all tracks commentary, selected lowest index", True


def is_probe_readable(path: Path) -> bool:
    try:
        _ = probe_media(path)
        return True
    except ProbeError:
        return False


def _parse_video_info(stream: JsonDict) -> VideoInfo:
    avg_fps = _parse_fps(_read_str(stream.get("avg_frame_rate")))
    real_fps = _parse_fps(_read_str(stream.get("r_frame_rate")))
    fps = avg_fps if avg_fps > 0 else real_fps
    vfr_source = _detect_vfr(stream, avg_fps=avg_fps, real_fps=real_fps)

    transfer = _read_str(stream.get("color_transfer"))
    primaries = _read_str(stream.get("color_primaries"))
    hdr = bool(transfer in _HDR_TRANSFER and primaries == "bt2020")
    hdr_format: str | None = None
    if hdr:
        if transfer == "smpte2084":
            hdr_format = "HDR10"
        elif transfer == "arib-std-b67":
            hdr_format = "HLG"

    return VideoInfo(
        codec=_read_str(stream.get("codec_name")),
        width=_read_int(stream.get("width")),
        height=_read_int(stream.get("height")),
        fps=fps,
        fps_mode="vfr" if vfr_source else "cfr",
        color_space=_read_str(stream.get("color_space")),
        color_primaries=primaries,
        color_transfer=transfer,
        bit_depth=_parse_bit_depth(stream),
        hdr=hdr,
        hdr_format=hdr_format,
        vfr_source=vfr_source,
    )


def _detect_vfr(stream: JsonDict, avg_fps: float, real_fps: float) -> bool:
    if avg_fps <= 0 or real_fps <= 0:
        frame_rate_mode = _read_str(stream.get("r_frame_rate"))
        return frame_rate_mode in {"0/0", "N/A"}
    return abs(avg_fps - real_fps) > 0.01


def _parse_audio_track(stream: JsonDict, audio_index: int) -> AudioTrackInfo:
    disposition = _as_dict(stream.get("disposition"))
    tags = _as_dict(stream.get("tags"))
    language = _read_str(tags.get("language"))
    return AudioTrackInfo(
        index=_read_int(stream.get("index")),
        audio_index=audio_index,
        codec=_read_str(stream.get("codec_name")),
        language=language,
        channels=_read_int(stream.get("channels")),
        sample_rate=_read_optional_int(stream.get("sample_rate")),
        is_default=bool(_read_int(disposition.get("default")) == 1),
        is_commentary=_is_commentary(tags),
    )


def _parse_fps(raw: str | None) -> float:
    if not raw or raw in {"0/0", "N/A"}:
        return 0.0
    if "/" in raw:
        left, right = raw.split("/", maxsplit=1)
        try:
            numerator = float(left)
            denominator = float(right)
        except ValueError:
            return 0.0
        if denominator == 0:
            return 0.0
        return numerator / denominator
    try:
        return float(raw)
    except ValueError:
        return 0.0


def _parse_bit_depth(stream: JsonDict) -> int:
    bits_raw = _read_optional_int(stream.get("bits_per_raw_sample"))
    if bits_raw is not None and bits_raw > 0:
        return bits_raw
    pix_fmt = _read_str(stream.get("pix_fmt"))
    if not pix_fmt:
        return 8
    for marker in ("12", "10"):
        if marker in pix_fmt:
            return int(marker)
    return 8


def _is_commentary(tags: JsonDict) -> bool:
    text_parts = [
        _read_str(tags.get("title")),
        _read_str(tags.get("handler_name")),
        _read_str(tags.get("comment")),
    ]
    content = " ".join(part for part in text_parts if part).lower()
    return "commentary" in content or "comment" in content


def _pick_video_stream(streams: list[JsonDict]) -> JsonDict | None:
    for stream in streams:
        if _read_str(stream.get("codec_type")) == "video":
            return stream
    return None


def _is_audio_stream(stream: JsonDict) -> bool:
    return _read_str(stream.get("codec_type")) == "audio"


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


def _as_list(value: object) -> list[JsonDict]:
    if isinstance(value, list):
        result: list[JsonDict] = []
        for item in cast(list[object], value):
            if isinstance(item, dict):
                result.append(cast(JsonDict, item))
        return result
    return []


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
