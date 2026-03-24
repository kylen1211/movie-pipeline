from __future__ import annotations

import json
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

JsonDict = dict[str, object]


class MixError(RuntimeError):
    return_code: int
    stderr: str
    ffmpeg_cmd: str

    def __init__(self, message: str, *, return_code: int, stderr: str, ffmpeg_cmd: str) -> None:
        super().__init__(message)
        self.return_code = return_code
        self.stderr = stderr
        self.ffmpeg_cmd = ffmpeg_cmd


@dataclass(slots=True)
class MixResult:
    encoder: str | None
    duration_sec: float
    sample_rate: int | None
    channels: int | None
    ffmpeg_cmd: str
    ffmpeg_stderr: str


def mix_audio(
    *,
    proxy_audio: Path,
    voiceover_audio: Path,
    output_path: Path,
    bg_volume_db: float = -20.0,
    duck_ratio: float = 20.0,
    attack_ms: float = 200.0,
    release_ms: float = 500.0,
) -> MixResult:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    filter_complex = (
        f"[0:a]volume={bg_volume_db}dB[bg];"
        f"[bg][1:a]sidechaincompress=threshold=0.01:ratio={duck_ratio}:"
        f"attack={attack_ms}:release={release_ms}[ducked];"
        "[ducked][1:a]amix=inputs=2:duration=longest:dropout_transition=0[mixed]"
    )
    cmd = [
        "ffmpeg",
        "-i",
        str(proxy_audio),
        "-i",
        str(voiceover_audio),
        "-filter_complex",
        filter_complex,
        "-map",
        "[mixed]",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-y",
        str(output_path),
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise MixError(
            f"FFmpeg mix failed (exit {completed.returncode})",
            return_code=completed.returncode,
            stderr=completed.stderr,
            ffmpeg_cmd=_join_cmd(cmd),
        )

    probe = _probe_audio(output_path)
    return MixResult(
        encoder=_read_str(probe.get("codec_name")),
        duration_sec=_read_float(probe.get("duration")),
        sample_rate=_read_optional_int(probe.get("sample_rate")),
        channels=_read_optional_int(probe.get("channels")),
        ffmpeg_cmd=_join_cmd(cmd),
        ffmpeg_stderr=completed.stderr,
    )


def _probe_audio(path: Path) -> JsonDict:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(path),
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise MixError(
            f"ffprobe failed ({completed.returncode}) for {path}",
            return_code=completed.returncode,
            stderr=completed.stderr,
            ffmpeg_cmd=_join_cmd(cmd),
        )
    try:
        payload = cast(object, json.loads(completed.stdout))
    except json.JSONDecodeError as exc:
        raise MixError(
            "ffprobe output is not valid JSON",
            return_code=1,
            stderr=f"{completed.stderr}\n{exc}",
            ffmpeg_cmd=_join_cmd(cmd),
        ) from exc

    if not isinstance(payload, dict):
        raise MixError(
            "ffprobe output must be a JSON object",
            return_code=1,
            stderr=completed.stderr,
            ffmpeg_cmd=_join_cmd(cmd),
        )

    data = cast(JsonDict, payload)
    streams_raw = data.get("streams")
    if not isinstance(streams_raw, list):
        return {}

    streams = cast(list[object], streams_raw)
    for item in streams:
        if not isinstance(item, dict):
            continue
        stream = cast(JsonDict, item)
        if stream.get("codec_type") == "audio":
            format_data = data.get("format")
            duration = 0.0
            if isinstance(format_data, dict):
                duration = _read_float(cast(JsonDict, format_data).get("duration"))
            if duration <= 0:
                duration = _read_float(stream.get("duration"))
            out = dict(stream)
            out["duration"] = duration
            return out
    return {}


def _join_cmd(cmd: list[str]) -> str:
    return " ".join(shlex.quote(item) for item in cmd)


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


def _read_optional_int(value: object) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return None
    return None
