from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

JsonDict = dict[str, object]


class QcError(RuntimeError):
    stderr: str

    def __init__(self, message: str, *, stderr: str = "") -> None:
        super().__init__(message)
        self.stderr = stderr


@dataclass(slots=True)
class LoudnessReport:
    measured_lufs: float
    measured_tp_dbtp: float
    measured_lra_lu: float
    duration_sec: float
    sample_rate: int
    channels: int


def measure_loudness(output_audio: Path) -> LoudnessReport:
    probe = _probe_audio(output_audio)
    loudness = _measure_loudnorm(output_audio)
    return LoudnessReport(
        measured_lufs=loudness["measured_lufs"],
        measured_tp_dbtp=loudness["measured_tp_dbtp"],
        measured_lra_lu=loudness["measured_lra_lu"],
        duration_sec=probe["duration_sec"],
        sample_rate=int(probe["sample_rate"]),
        channels=int(probe["channels"]),
    )


def build_audio_mix_report(
    *,
    bg_volume_db: float,
    duck_ratio: float,
    attack_ms: float,
    release_ms: float,
    target_lufs: float,
    target_tp: float,
    target_lra: float,
    pass1_measured: JsonDict,
    output: LoudnessReport,
) -> JsonDict:
    lufs_in_range = -16.0 <= output.measured_lufs <= -12.0
    _TP_TOLERANCE = 0.5
    tp_below_limit = output.measured_tp_dbtp <= target_tp + _TP_TOLERANCE
    overall = "pass" if lufs_in_range and tp_below_limit else "fail"
    return {
        "version": "0.1",
        "mixing": {
            "bg_volume_db": bg_volume_db,
            "duck_method": "sidechaincompress",
            "duck_ratio": duck_ratio,
            "attack_ms": attack_ms,
            "release_ms": release_ms,
        },
        "loudnorm": {
            "target_lufs": target_lufs,
            "target_tp": target_tp,
            "target_lra": target_lra,
            "pass1_measured": pass1_measured,
            "linear": True,
        },
        "output": {
            "measured_lufs": output.measured_lufs,
            "measured_tp_dbtp": output.measured_tp_dbtp,
            "measured_lra_lu": output.measured_lra_lu,
            "duration_sec": output.duration_sec,
            "sample_rate": output.sample_rate,
            "channels": output.channels,
        },
        "qc": {
            "lufs_in_range": lufs_in_range,
            "tp_below_limit": tp_below_limit,
            "overall": overall,
        },
    }


def _probe_audio(path: Path) -> dict[str, float | int]:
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
        raise QcError(
            f"ffprobe failed ({completed.returncode}) for {path}",
            stderr=completed.stderr,
        )
    try:
        payload = cast(object, json.loads(completed.stdout))
    except json.JSONDecodeError as exc:
        raise QcError(f"ffprobe output is not valid JSON: {exc}", stderr=completed.stderr) from exc
    if not isinstance(payload, dict):
        raise QcError("ffprobe output must be a JSON object", stderr=completed.stderr)

    data = cast(JsonDict, payload)
    streams_raw = data.get("streams")
    streams: list[JsonDict] = []
    if isinstance(streams_raw, list):
        for item in cast(list[object], streams_raw):
            if isinstance(item, dict):
                streams.append(cast(JsonDict, item))

    audio_stream: JsonDict = {}
    for item in streams:
        if item.get("codec_type") == "audio":
            audio_stream = item
            break

    format_data_raw = data.get("format")
    format_data = cast(JsonDict, format_data_raw) if isinstance(format_data_raw, dict) else {}
    duration_sec = _to_float(format_data.get("duration"))
    if duration_sec <= 0:
        duration_sec = _to_float(audio_stream.get("duration"))

    sample_rate = int(_to_float(audio_stream.get("sample_rate")))
    channels = int(_to_float(audio_stream.get("channels")))
    return {
        "duration_sec": duration_sec,
        "sample_rate": sample_rate,
        "channels": channels,
    }


def _measure_loudnorm(path: Path) -> dict[str, float]:
    cmd = [
        "ffmpeg",
        "-i",
        str(path),
        "-af",
        "loudnorm=I=-14:TP=-1:LRA=11:print_format=json",
        "-f",
        "null",
        "-",
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise QcError(
            f"ffmpeg loudnorm measure failed ({completed.returncode})",
            stderr=completed.stderr,
        )

    payload = _extract_loudnorm_json(completed.stderr)
    return {
        "measured_lufs": _to_float(payload.get("input_i")),
        "measured_tp_dbtp": _to_float(payload.get("input_tp")),
        "measured_lra_lu": _to_float(payload.get("input_lra")),
    }


def _extract_loudnorm_json(stderr: str) -> JsonDict:
    matches: list[str] = re.findall(r"\{[\s\S]*?\}", stderr)
    for raw in reversed(matches):
        try:
            parsed = cast(object, json.loads(raw))
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and "input_i" in parsed:
            return cast(JsonDict, parsed)
    raise QcError("Cannot parse loudnorm JSON from ffmpeg stderr", stderr=stderr)


def _to_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        normalized = value.strip()
        if normalized in {"inf", "-inf", "nan", "-nan"}:
            return 0.0
        try:
            return float(normalized)
        except ValueError:
            return 0.0
    return 0.0
