from __future__ import annotations

import socket
import subprocess
from pathlib import Path

JsonDict = dict[str, object]


class TranscodeError(RuntimeError):
    return_code: int
    stderr: str

    def __init__(self, message: str, *, return_code: int, stderr: str) -> None:
        super().__init__(message)
        self.return_code = return_code
        self.stderr = stderr


def transcode_proxy(
    input_path: Path,
    output_path: Path,
    *,
    proxy_height: int,
    target_fps: int,
    allow_hwaccel: bool,
) -> tuple[bool, str]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if allow_hwaccel:
        hw_cmd = _build_proxy_cmd(
            input_path=input_path,
            output_path=output_path,
            proxy_height=proxy_height,
            target_fps=target_fps,
            use_hwaccel=True,
        )
        hw_proc = _run_ffmpeg(hw_cmd)
        if hw_proc.returncode == 0:
            return True, hw_proc.stderr

        sw_cmd = _build_proxy_cmd(
            input_path=input_path,
            output_path=output_path,
            proxy_height=proxy_height,
            target_fps=target_fps,
            use_hwaccel=False,
        )
        sw_proc = _run_ffmpeg(sw_cmd)
        if sw_proc.returncode == 0:
            fallback_stderr = f"HW failed and fell back to SW.\n{hw_proc.stderr}\n{sw_proc.stderr}"
            return False, fallback_stderr
        raise TranscodeError(
            "ffmpeg transcode failed with both hw and sw encoders",
            return_code=sw_proc.returncode,
            stderr=f"[hw]\n{hw_proc.stderr}\n[sw]\n{sw_proc.stderr}",
        )

    sw_cmd = _build_proxy_cmd(
        input_path=input_path,
        output_path=output_path,
        proxy_height=proxy_height,
        target_fps=target_fps,
        use_hwaccel=False,
    )
    sw_proc = _run_ffmpeg(sw_cmd)
    if sw_proc.returncode != 0:
        raise TranscodeError(
            "ffmpeg transcode failed with software encoder",
            return_code=sw_proc.returncode,
            stderr=sw_proc.stderr,
        )
    return False, sw_proc.stderr


def extract_audio(input_path: Path, output_path: Path, track_index: int) -> str:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-i",
        str(input_path),
        "-map",
        f"0:a:{track_index}",
        "-c:a",
        "pcm_s16le",
        "-ar",
        "44100",
        "-ac",
        "1",
        "-y",
        str(output_path),
    ]
    proc = _run_ffmpeg(cmd)
    if proc.returncode != 0:
        raise TranscodeError(
            f"ffmpeg audio extraction failed for track {track_index}",
            return_code=proc.returncode,
            stderr=proc.stderr,
        )
    return proc.stderr


def get_tool_versions() -> JsonDict:
    return {
        "ffmpeg": _tool_version("ffmpeg"),
        "ffprobe": _tool_version("ffprobe"),
        "hostname": socket.gethostname(),
    }


def _build_proxy_cmd(
    *,
    input_path: Path,
    output_path: Path,
    proxy_height: int,
    target_fps: int,
    use_hwaccel: bool,
) -> list[str]:
    common = [
        "ffmpeg",
        "-i",
        str(input_path),
        "-map",
        "0:v:0",
        "-vf",
        f"scale=-2:{proxy_height}",
        "-r",
        str(target_fps),
        "-fps_mode",
        "cfr",
    ]
    if use_hwaccel:
        codec_args = ["-c:v", "h264_videotoolbox", "-b:v", "2000k"]
    else:
        codec_args = ["-c:v", "libx264", "-preset", "medium", "-crf", "23"]
    tail = ["-pix_fmt", "yuv420p", "-movflags", "+faststart", "-y", str(output_path)]
    return common + codec_args + tail


def _run_ffmpeg(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _tool_version(tool: str) -> str:
    proc = subprocess.run([tool, "-version"], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return "unknown"
    first_line = proc.stdout.splitlines()[0] if proc.stdout else ""
    return first_line.strip() or "unknown"
