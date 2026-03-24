from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import cast


def measure_loudness(wav_path: Path, target_lufs: float) -> dict[str, float]:
    cmd = [
        "ffmpeg",
        "-i",
        str(wav_path),
        "-af",
        f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:print_format=json",
        "-f",
        "null",
        "-",
    ]
    completed = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        raise RuntimeError(f"FFmpeg loudnorm pass1 failed: {completed.stderr.strip()}")

    payload = _extract_loudnorm_json(completed.stderr)
    return {
        "input_i": _as_float_or_neg_inf(payload.get("input_i")),
        "input_tp": _as_float_or_neg_inf(payload.get("input_tp")),
        "input_lra": _as_float_or_neg_inf(payload.get("input_lra")),
        "input_thresh": _as_float_or_neg_inf(payload.get("input_thresh")),
    }


def is_silent(measured: dict[str, float]) -> bool:
    """Check if measured loudness indicates pure silence (-inf values)."""
    import math

    return math.isinf(measured["input_i"]) and measured["input_i"] < 0


def normalize_loudness(
    wav_path: Path,
    output_path: Path,
    target_lufs: float,
    measured: dict[str, float],
    *,
    output_sample_rate: int,
    output_channels: int,
) -> None:
    temp_output = output_path.with_name(output_path.stem + ".normalized.wav")
    cmd = [
        "ffmpeg",
        "-i",
        str(wav_path),
        "-af",
        (
            "loudnorm="
            f"I={target_lufs}:TP=-1.5:LRA=11:"
            f"measured_I={measured['input_i']}:"
            f"measured_TP={measured['input_tp']}:"
            f"measured_LRA={measured['input_lra']}:"
            f"measured_thresh={measured['input_thresh']}:"
            "linear=true"
        ),
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(output_sample_rate),
        "-ac",
        str(output_channels),
        "-y",
        str(temp_output),
    ]
    completed = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        raise RuntimeError(f"FFmpeg loudnorm pass2 failed: {completed.stderr.strip()}")

    _ = temp_output.replace(output_path)


def _extract_loudnorm_json(stderr_text: str) -> dict[str, object]:
    end = stderr_text.rfind("}")
    if end < 0:
        raise RuntimeError("Cannot parse loudnorm JSON: missing closing brace")

    start = stderr_text.rfind("{", 0, end + 1)
    while start >= 0:
        snippet = stderr_text[start : end + 1]
        try:
            parsed = cast(object, json.loads(snippet))
        except json.JSONDecodeError:
            start = stderr_text.rfind("{", 0, start)
            continue
        if isinstance(parsed, dict):
            return cast(dict[str, object], parsed)
        break
    raise RuntimeError("Cannot parse loudnorm JSON payload")


def _as_float_or_neg_inf(value: object) -> float:
    import math

    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        stripped = value.strip()
        if stripped == "-inf":
            return -math.inf
        try:
            return float(stripped)
        except ValueError as exc:
            raise RuntimeError(f"Invalid loudnorm value: {value}") from exc
    raise RuntimeError(f"Invalid loudnorm value type: {type(value)!r}")
