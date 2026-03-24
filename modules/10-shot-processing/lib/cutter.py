from __future__ import annotations

import logging
import subprocess
from pathlib import Path

JsonDict = dict[str, object]


def cut_shot(
    *,
    proxy_path: Path,
    output_path: Path,
    in_point: float,
    out_point: float,
    target_width: int,
    target_height: int,
    logger: logging.Logger,
) -> bool:
    duration = round(out_point - in_point, 3)
    if duration <= 0:
        logger.warning("Invalid shot duration: in=%.3f out=%.3f", in_point, out_point)
        return False

    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{in_point:.3f}",
        "-i",
        str(proxy_path),
        "-t",
        f"{duration:.3f}",
        "-vf",
        f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease,"
        f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "23",
        "-an",
        "-movflags",
        "+faststart",
        str(output_path),
    ]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        logger.error("FFmpeg cut failed for %s: %s", output_path.name, result.stderr[-500:])
        return False
    return True


def probe_resolution(path: Path) -> tuple[int, int]:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "csv=p=0",
        str(path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        return 0, 0
    parts = result.stdout.strip().split(",")
    if len(parts) >= 2:
        try:
            return int(parts[0]), int(parts[1])
        except ValueError:
            pass
    return 0, 0


def detect_black_frames(path: Path, threshold: float = 0.5) -> float:
    cmd = [
        "ffmpeg",
        "-i",
        str(path),
        "-vf",
        f"blackdetect=d={threshold}:pix_th=0.10",
        "-an",
        "-f",
        "null",
        "-",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    total_black = 0.0
    for line in result.stderr.splitlines():
        if "black_duration:" in line:
            for part in line.split():
                if part.startswith("black_duration:"):
                    try:
                        total_black += float(part.split(":")[1])
                    except (ValueError, IndexError):
                        pass
    return total_black
