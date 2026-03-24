from __future__ import annotations

import json
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

JsonDict = dict[str, object]


class LoudnormError(RuntimeError):
    return_code: int
    stderr: str
    ffmpeg_cmd: str

    def __init__(self, message: str, *, return_code: int, stderr: str, ffmpeg_cmd: str) -> None:
        super().__init__(message)
        self.return_code = return_code
        self.stderr = stderr
        self.ffmpeg_cmd = ffmpeg_cmd


@dataclass(slots=True)
class LoudnormResult:
    measured_lufs: float
    measured_tp: float
    measured_lra: float
    pass1_data: JsonDict
    pass2_cmd: str


def normalize(
    *,
    input_path: Path,
    output_path: Path,
    target_lufs: float = -14.0,
    target_tp: float = -1.0,
    target_lra: float = 11.0,
) -> LoudnormResult:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pass1_filter = f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={target_lra}:print_format=json"
    pass1_cmd = [
        "ffmpeg",
        "-i",
        str(input_path),
        "-af",
        pass1_filter,
        "-f",
        "null",
        "-",
    ]
    pass1 = subprocess.run(pass1_cmd, capture_output=True, text=True, check=False)
    if pass1.returncode != 0:
        raise LoudnormError(
            f"ffmpeg loudnorm pass1 failed (exit {pass1.returncode})",
            return_code=pass1.returncode,
            stderr=pass1.stderr,
            ffmpeg_cmd=_join_cmd(pass1_cmd),
        )

    measured = _extract_loudnorm_json(pass1.stderr)
    measured_i = _to_float(measured.get("input_i"))
    measured_tp = _to_float(measured.get("input_tp"))
    measured_lra = _to_float(measured.get("input_lra"))
    measured_thresh = _to_float(measured.get("input_thresh"))
    offset = _to_float(measured.get("target_offset"))

    pass2_filter = (
        f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={target_lra}:"
        f"measured_I={measured_i}:measured_TP={measured_tp}:measured_LRA={measured_lra}:"
        f"measured_thresh={measured_thresh}:offset={offset}:linear=true"
    )
    pass2_cmd = [
        "ffmpeg",
        "-i",
        str(input_path),
        "-af",
        pass2_filter,
        "-ar",
        "48000",
        "-ac",
        "2",
        "-y",
        str(output_path),
    ]
    pass2 = subprocess.run(pass2_cmd, capture_output=True, text=True, check=False)
    if pass2.returncode != 0:
        raise LoudnormError(
            f"ffmpeg loudnorm pass2 failed (exit {pass2.returncode})",
            return_code=pass2.returncode,
            stderr=pass2.stderr,
            ffmpeg_cmd=_join_cmd(pass2_cmd),
        )

    return LoudnormResult(
        measured_lufs=measured_i,
        measured_tp=measured_tp,
        measured_lra=measured_lra,
        pass1_data=measured,
        pass2_cmd=_join_cmd(pass2_cmd),
    )


def _extract_loudnorm_json(stderr: str) -> JsonDict:
    matches: list[str] = re.findall(r"\{[\s\S]*?\}", stderr)
    for raw in reversed(matches):
        try:
            parsed = cast(object, json.loads(raw))
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and "input_i" in parsed:
            return cast(JsonDict, parsed)
    raise LoudnormError(
        "Cannot parse loudnorm JSON from ffmpeg stderr",
        return_code=1,
        stderr=stderr,
        ffmpeg_cmd="",
    )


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


def _join_cmd(cmd: list[str]) -> str:
    return " ".join(shlex.quote(item) for item in cmd)
