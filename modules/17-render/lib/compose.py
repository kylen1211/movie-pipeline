from __future__ import annotations

import json
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ComposeError(RuntimeError):
    return_code: int
    stderr: str
    ffmpeg_cmd: str

    def __init__(self, message: str, *, return_code: int, stderr: str, ffmpeg_cmd: str) -> None:
        super().__init__(message)
        self.return_code = return_code
        self.stderr = stderr
        self.ffmpeg_cmd = ffmpeg_cmd


@dataclass(slots=True)
class OutputPlan:
    width: int
    height: int
    output_resolution: str
    upscaled: bool


@dataclass(slots=True)
class RenderResult:
    encoder: str
    hwaccel_used: bool
    render_time_sec: float
    ffmpeg_cmd: str
    ffmpeg_stderr: str
    subtitles_burned: bool = False


def build_output_plan(
    *,
    source_width: int,
    source_height: int,
    output_resolution: str,
    allow_upscale: bool,
) -> OutputPlan:
    if source_width <= 0 or source_height <= 0:
        raise ValueError("Source resolution is missing or invalid")

    if output_resolution == "source":
        return OutputPlan(
            width=source_width,
            height=source_height,
            output_resolution=f"{source_width}x{source_height}",
            upscaled=False,
        )

    if output_resolution == "1080p":
        target_width, target_height = 1920, 1080
    elif output_resolution == "720p":
        target_width, target_height = 1280, 720
    else:
        raise ValueError(f"Unsupported output_resolution: {output_resolution}")

    source_is_lower = source_width < target_width or source_height < target_height
    if source_is_lower and not allow_upscale:
        return OutputPlan(
            width=source_width,
            height=source_height,
            output_resolution=f"{source_width}x{source_height}",
            upscaled=False,
        )

    return OutputPlan(
        width=target_width,
        height=target_height,
        output_resolution=f"{target_width}x{target_height}",
        upscaled=source_is_lower,
    )


def render_video(
    *,
    video_input: Path,
    audio_input: Path,
    output_path: Path,
    plan: OutputPlan,
    video_duration_sec: float,
    audio_duration_sec: float,
    output_fps: int,
    video_bitrate_kbps: int,
    audio_bitrate_kbps: int,
    allow_hwaccel: bool,
    subtitle_path: Path | None = None,
    audio_pre_mixed: bool = False,
) -> RenderResult:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    audio_filter = _audio_filter(
        video_duration_sec=video_duration_sec,
        audio_duration_sec=audio_duration_sec,
        pre_mixed=audio_pre_mixed,
    )
    vf_chain, af_chain, subtitles_burned = build_filter_graph(
        plan=plan,
        audio_filter=audio_filter,
        subtitle_path=subtitle_path,
    )

    start = time.perf_counter()
    if allow_hwaccel:
        hw_cmd = _build_ffmpeg_cmd(
            video_input=video_input,
            audio_input=audio_input,
            output_path=output_path,
            vf_chain=vf_chain,
            af_chain=af_chain,
            video_duration_sec=video_duration_sec,
            output_fps=output_fps,
            video_bitrate_kbps=video_bitrate_kbps,
            audio_bitrate_kbps=audio_bitrate_kbps,
            encoder="h264_videotoolbox",
        )
        hw_proc = _run_ffmpeg(hw_cmd)
        if hw_proc.returncode == 0:
            return RenderResult(
                encoder="h264_videotoolbox",
                hwaccel_used=True,
                render_time_sec=round(time.perf_counter() - start, 3),
                ffmpeg_cmd=_join_cmd(hw_cmd),
                ffmpeg_stderr=hw_proc.stderr,
                subtitles_burned=subtitles_burned,
            )

        sw_cmd = _build_ffmpeg_cmd(
            video_input=video_input,
            audio_input=audio_input,
            output_path=output_path,
            vf_chain=vf_chain,
            af_chain=af_chain,
            video_duration_sec=video_duration_sec,
            output_fps=output_fps,
            video_bitrate_kbps=video_bitrate_kbps,
            audio_bitrate_kbps=audio_bitrate_kbps,
            encoder="libx264",
        )
        sw_proc = _run_ffmpeg(sw_cmd)
        if sw_proc.returncode == 0:
            stderr = f"[hw_failed]\n{hw_proc.stderr}\n[sw_ok]\n{sw_proc.stderr}"
            return RenderResult(
                encoder="libx264",
                hwaccel_used=False,
                render_time_sec=round(time.perf_counter() - start, 3),
                ffmpeg_cmd=_join_cmd(sw_cmd),
                ffmpeg_stderr=stderr,
                subtitles_burned=subtitles_burned,
            )

        raise ComposeError(
            f"FFmpeg render failed (exit {sw_proc.returncode})",
            return_code=sw_proc.returncode,
            stderr=f"[hw]\n{hw_proc.stderr}\n[sw]\n{sw_proc.stderr}",
            ffmpeg_cmd=_join_cmd(sw_cmd),
        )

    sw_cmd = _build_ffmpeg_cmd(
        video_input=video_input,
        audio_input=audio_input,
        output_path=output_path,
        vf_chain=vf_chain,
        af_chain=af_chain,
        video_duration_sec=video_duration_sec,
        output_fps=output_fps,
        video_bitrate_kbps=video_bitrate_kbps,
        audio_bitrate_kbps=audio_bitrate_kbps,
        encoder="libx264",
    )
    sw_proc = _run_ffmpeg(sw_cmd)
    if sw_proc.returncode != 0:
        raise ComposeError(
            f"FFmpeg render failed (exit {sw_proc.returncode})",
            return_code=sw_proc.returncode,
            stderr=sw_proc.stderr,
            ffmpeg_cmd=_join_cmd(sw_cmd),
        )
    return RenderResult(
        encoder="libx264",
        hwaccel_used=False,
        render_time_sec=round(time.perf_counter() - start, 3),
        ffmpeg_cmd=_join_cmd(sw_cmd),
        ffmpeg_stderr=sw_proc.stderr,
        subtitles_burned=subtitles_burned,
    )


@dataclass(slots=True)
class EdlClip:
    in_point: float
    out_point: float
    timeline_start: float
    timeline_end: float
    transition_type: str = "cut"
    transition_duration: float = 0.0


_MAX_FILTERGRAPH_CLIPS = 200
_SUPPORTED_TRANSITIONS: frozenset[str] = frozenset({"cut", "dissolve", "fade_in", "fade_out"})
_MAX_XFADE_TRANSITIONS = 50


def load_edl_clips(edl_path: Path) -> tuple[list[EdlClip], float]:
    with edl_path.open("r", encoding="utf-8") as f:
        edl: dict[str, Any] = json.load(f)

    tracks = edl.get("tracks")
    if not isinstance(tracks, dict):
        raise ComposeError(
            "EDL timeline missing 'tracks' object",
            return_code=-1,
            stderr="",
            ffmpeg_cmd="",
        )
    video_clips_raw = tracks.get("video")
    if not isinstance(video_clips_raw, list) or len(video_clips_raw) == 0:
        raise ComposeError(
            "EDL timeline has empty 'tracks.video'",
            return_code=-1,
            stderr="",
            ffmpeg_cmd="",
        )

    clips: list[EdlClip] = []
    for i, raw in enumerate(video_clips_raw):
        if not isinstance(raw, dict):
            raise ComposeError(
                f"EDL video clip #{i} is not an object",
                return_code=-1,
                stderr="",
                ffmpeg_cmd="",
            )

        t_type = "cut"
        t_dur = 0.0
        transition = raw.get("transition", {})
        if isinstance(transition, dict):
            raw_type = str(transition.get("type", "cut")).strip()
            t_type = raw_type if raw_type in _SUPPORTED_TRANSITIONS else "cut"
            if t_type in ("dissolve", "fade_in", "fade_out"):
                t_dur = float(transition.get("duration", 0.0))

        in_pt = float(raw.get("in_point", 0))
        out_pt = float(raw.get("out_point", 0))
        if out_pt <= in_pt:
            raise ComposeError(
                f"EDL video clip #{i} has out_point({out_pt}) <= in_point({in_pt})",
                return_code=-1,
                stderr="",
                ffmpeg_cmd="",
            )
        clips.append(
            EdlClip(
                in_point=in_pt,
                out_point=out_pt,
                timeline_start=float(raw.get("timeline_start", 0)),
                timeline_end=float(raw.get("timeline_end", 0)),
                transition_type=t_type,
                transition_duration=t_dur,
            )
        )

    clips.sort(key=lambda c: c.timeline_start)

    edl_duration = edl.get("actual_duration_sec")
    if not isinstance(edl_duration, (int, float)) or edl_duration <= 0:
        edl_duration = sum(c.out_point - c.in_point for c in clips)

    return clips, float(edl_duration)


def _build_edl_video_filter_parts(
    *,
    clips: list[EdlClip],
    n: int,
    edl_duration_sec: float,
    frame_dur: float,
    gap_threshold: float,
    use_xfade: bool,
    tpad_buffer: float,
) -> list[str]:
    def _q(val: float) -> float:
        return round(val / frame_dur) * frame_dur

    filter_parts: list[str] = []
    seg_labels: list[str] = []
    seg_clip_idx: list[int] = []
    seg_durs: list[float] = []
    seg_idx = 0

    last_valid_pos = 0.0
    for c in clips:
        if (c.out_point - c.in_point) >= frame_dur:
            last_valid_pos = max(last_valid_pos, c.out_point)

    leading_gap = _q(clips[0].timeline_start) if clips else 0.0
    if leading_gap > gap_threshold:
        label = f"v{seg_idx}"
        lead_fade_dur = min(0.5, leading_gap)
        filter_parts.append(
            f"[0:v]trim=start={clips[0].in_point:.6f}:duration={frame_dur:.6f}"
            + f",setpts=PTS-STARTPTS"
            + f",tpad=stop_mode=clone:stop_duration={leading_gap:.6f}"
            + f",fade=t=in:st=0:d={lead_fade_dur:.6f}[{label}]"
        )
        seg_labels.append(label)
        seg_clip_idx.append(-1)
        seg_durs.append(frame_dur + leading_gap)
        seg_idx += 1

    for i, clip in enumerate(clips):
        source_dur = clip.out_point - clip.in_point
        label = f"v{seg_idx}"
        next_clip = clips[i + 1] if i + 1 < n else None

        if next_clip is not None:
            gap_after = _q(next_clip.timeline_start - clip.timeline_end)
        else:
            gap_after = _q(edl_duration_sec - clip.timeline_end)
        if gap_after < gap_threshold:
            gap_after = 0.0

        if source_dur < frame_dur:
            safe_start = max(0.0, min(clip.in_point, last_valid_pos) - 2 * frame_dur)
            timeline_dur = clip.timeline_end - clip.timeline_start
            pad_dur = _q(max(0.0, timeline_dur - frame_dur + gap_after))
            if pad_dur > gap_threshold:
                filter_parts.append(
                    f"[0:v]trim=start={safe_start:.6f}:duration={frame_dur:.6f}"
                    + f",setpts=PTS-STARTPTS"
                    + f",tpad=stop_mode=clone:stop_duration={pad_dur:.6f}[{label}]"
                )
                eff_dur = frame_dur + pad_dur
            else:
                filter_parts.append(
                    f"[0:v]trim=start={safe_start:.6f}:duration={frame_dur:.6f}"
                    + f",setpts=PTS-STARTPTS[{label}]"
                )
                eff_dur = frame_dur
            seg_labels.append(label)
            seg_clip_idx.append(i)
            seg_durs.append(eff_dur)
            seg_idx += 1
            continue

        chain: list[str] = [
            f"trim=start={clip.in_point:.6f}:duration={source_dur:.6f}",
            "setpts=PTS-STARTPTS",
        ]

        if clip.transition_type == "fade_in" and clip.transition_duration > 0:
            d = clip.transition_duration
            if source_dur > d:
                chain.append(f"fade=t=in:st=0:d={d:.6f}")

        if (
            next_clip is not None
            and next_clip.transition_type == "fade_out"
            and next_clip.transition_duration > 0
        ):
            fd = next_clip.transition_duration
            if source_dur > fd:
                chain.append(f"fade=t=out:st={source_dur - fd:.6f}:d={fd:.6f}")

        eff_dur = source_dur
        if gap_after > gap_threshold:
            eff_dur += gap_after
            chain.append(f"tpad=stop_mode=clone:stop_duration={gap_after:.6f}")
            if gap_after > 3 * frame_dur:
                gap_fade_dur = min(0.3, gap_after * 0.5)
                gap_fade_start = source_dur + gap_after - gap_fade_dur
                chain.append(f"fade=t=out:st={gap_fade_start:.6f}:d={gap_fade_dur:.6f}")

        filter_parts.append("[0:v]" + ",".join(chain) + f"[{label}]")
        seg_labels.append(label)
        seg_clip_idx.append(i)
        seg_durs.append(eff_dur)
        seg_idx += 1

    if not seg_labels:
        raise ValueError("No segments to assemble")

    if use_xfade:
        groups: list[list[int]] = []
        current_group: list[int] = [0]
        for si in range(1, len(seg_labels)):
            ci = seg_clip_idx[si]
            if ci >= 0 and clips[ci].transition_type == "dissolve":
                groups.append(current_group)
                current_group = [si]
            else:
                current_group.append(si)
        groups.append(current_group)

        group_durs = [sum(seg_durs[si] for si in grp) for grp in groups]

        running_dur = group_durs[0]
        for gi in range(1, len(groups)):
            first_si = groups[gi][0]
            ci = seg_clip_idx[first_si]
            x_dur = clips[ci].transition_duration if ci >= 0 else 0.0
            if running_dur <= x_dur + 0.001:
                raise ValueError(
                    f"Group {gi - 1} accumulated duration {running_dur:.3f}s too short "
                    + f"for dissolve {x_dur:.3f}s"
                )
            running_dur += group_durs[gi] - x_dur

        group_labels: list[str] = []
        need_settb = len(groups) > 1
        for gi, grp in enumerate(groups):
            if len(grp) == 1:
                if need_settb:
                    tb_label = f"tb{gi}"
                    filter_parts.append(f"[{seg_labels[grp[0]]}]settb=AVTB[{tb_label}]")
                    group_labels.append(tb_label)
                else:
                    group_labels.append(seg_labels[grp[0]])
            else:
                g_label = f"g{gi}"
                inputs = "".join(f"[{seg_labels[si]}]" for si in grp)
                settb_suffix = ",settb=AVTB" if need_settb else ""
                filter_parts.append(
                    inputs + f"concat=n={len(grp)}:v=1:a=0{settb_suffix}[{g_label}]"
                )
                group_labels.append(g_label)

        if len(groups) == 1:
            pre_tpad = group_labels[0]
        else:
            current_stream = group_labels[0]
            current_dur = group_durs[0]
            for gi in range(1, len(groups)):
                first_si = groups[gi][0]
                ci = seg_clip_idx[first_si]
                x_dur = clips[ci].transition_duration if ci >= 0 else 0.0
                safe_offset = max(0.0, min(current_dur - x_dur, current_dur - x_dur - 0.001))
                out_label = "vcatraw" if gi == len(groups) - 1 else f"xf{gi}"
                filter_parts.append(
                    f"[{current_stream}][{group_labels[gi]}]"
                    + f"xfade=transition=dissolve:duration={x_dur:.6f}:offset={safe_offset:.6f}"
                    + f"[{out_label}]"
                )
                current_stream = out_label
                current_dur += group_durs[gi] - x_dur
            pre_tpad = "vcatraw"
    else:
        if len(seg_labels) == 1:
            pre_tpad = seg_labels[0]
        else:
            inputs = "".join(f"[{l}]" for l in seg_labels)
            filter_parts.append(inputs + f"concat=n={len(seg_labels)}:v=1:a=0[vcatraw]")
            pre_tpad = "vcatraw"

    filter_parts.append(
        f"[{pre_tpad}]tpad=stop_mode=clone:stop_duration={tpad_buffer:.6f}[vcatpad]"
    )
    filter_parts.append(f"[vcatpad]trim=duration={edl_duration_sec:.6f},setpts=PTS-STARTPTS[vcat]")
    return filter_parts


def render_video_edl(
    *,
    video_input: Path,
    audio_input: Path,
    output_path: Path,
    plan: OutputPlan,
    clips: list[EdlClip],
    edl_duration_sec: float,
    audio_duration_sec: float,
    output_fps: int,
    video_bitrate_kbps: int,
    audio_bitrate_kbps: int,
    allow_hwaccel: bool,
    subtitle_path: Path | None = None,
    audio_pre_mixed: bool = False,
) -> RenderResult:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    n = len(clips)

    if n > _MAX_FILTERGRAPH_CLIPS:
        raise ComposeError(
            f"EDL has {n} clips (>{_MAX_FILTERGRAPH_CLIPS}), too many for filtergraph",
            return_code=-1,
            stderr="",
            ffmpeg_cmd="",
        )

    _GAP_THRESHOLD = 0.01
    _FRAME_DUR = 1.0 / max(output_fps, 1)

    dissolve_count = sum(1 for c in clips if c.transition_type == "dissolve")
    use_xfade = dissolve_count > 0 and dissolve_count <= _MAX_XFADE_TRANSITIONS and _XFADE_AVAILABLE

    total_xfade_dur = (
        sum(c.transition_duration for c in clips if c.transition_type == "dissolve")
        if use_xfade
        else 0.0
    )
    tpad_buffer = max(1.0, total_xfade_dur + 0.5)

    try:
        video_parts = _build_edl_video_filter_parts(
            clips=clips,
            n=n,
            edl_duration_sec=edl_duration_sec,
            frame_dur=_FRAME_DUR,
            gap_threshold=_GAP_THRESHOLD,
            use_xfade=use_xfade,
            tpad_buffer=tpad_buffer,
        )
    except (ValueError, ArithmeticError, ZeroDivisionError):
        if use_xfade:
            use_xfade = False
            video_parts = _build_edl_video_filter_parts(
                clips=clips,
                n=n,
                edl_duration_sec=edl_duration_sec,
                frame_dur=_FRAME_DUR,
                gap_threshold=_GAP_THRESHOLD,
                use_xfade=False,
                tpad_buffer=1.0,
            )
        else:
            raise

    vf_extra = [f"scale={plan.width}:{plan.height}:flags=lanczos"]
    subtitles_burned = False
    if subtitle_path is not None and subtitle_path.exists():
        if _ffmpeg_has_filter("subtitles"):
            escaped = str(subtitle_path).replace("\\", "\\\\").replace("'", "\\'")
            if subtitle_path.suffix.lower() == ".ass":
                vf_extra.append(f"subtitles=filename='{escaped}':original_size=1920x1080")
            else:
                vf_extra.append(f"subtitles=filename='{escaped}'")
            subtitles_burned = True
    vf_post = ",".join(vf_extra)

    audio_filter = _audio_filter(
        video_duration_sec=edl_duration_sec,
        audio_duration_sec=audio_duration_sec,
        pre_mixed=audio_pre_mixed,
    )

    def _assemble_fc(vparts: list[str]) -> str:
        parts = list(vparts)
        parts.append(f"[vcat]{vf_post}[vout]")
        parts.append(f"[1:a]{audio_filter}[aout]")
        return ";".join(parts)

    filter_complex = _assemble_fc(video_parts)

    start = time.perf_counter()
    encoders = (
        [("h264_videotoolbox", True), ("libx264", False)] if allow_hwaccel else [("libx264", False)]
    )

    last_proc: subprocess.CompletedProcess[str] | None = None
    last_cmd: list[str] = []
    all_stderr: list[str] = []

    for encoder, is_hw in encoders:
        last_cmd = _build_edl_ffmpeg_cmd(
            video_input=video_input,
            audio_input=audio_input,
            output_path=output_path,
            filter_complex=filter_complex,
            edl_duration_sec=edl_duration_sec,
            output_fps=output_fps,
            video_bitrate_kbps=video_bitrate_kbps,
            audio_bitrate_kbps=audio_bitrate_kbps,
            encoder=encoder,
        )
        last_proc = _run_ffmpeg(last_cmd)
        if last_proc.returncode == 0:
            return RenderResult(
                encoder=encoder,
                hwaccel_used=is_hw,
                render_time_sec=round(time.perf_counter() - start, 3),
                ffmpeg_cmd=_join_cmd(last_cmd),
                ffmpeg_stderr=last_proc.stderr,
                subtitles_burned=subtitles_burned,
            )
        tag = "hw" if is_hw else "sw"
        all_stderr.append(f"[{tag}]\n{last_proc.stderr}")

    if use_xfade:
        fallback_parts = _build_edl_video_filter_parts(
            clips=clips,
            n=n,
            edl_duration_sec=edl_duration_sec,
            frame_dur=_FRAME_DUR,
            gap_threshold=_GAP_THRESHOLD,
            use_xfade=False,
            tpad_buffer=1.0,
        )
        fallback_fc = _assemble_fc(fallback_parts)
        fallback_cmd = _build_edl_ffmpeg_cmd(
            video_input=video_input,
            audio_input=audio_input,
            output_path=output_path,
            filter_complex=fallback_fc,
            edl_duration_sec=edl_duration_sec,
            output_fps=output_fps,
            video_bitrate_kbps=video_bitrate_kbps,
            audio_bitrate_kbps=audio_bitrate_kbps,
            encoder="libx264",
        )
        fallback_proc = _run_ffmpeg(fallback_cmd)
        if fallback_proc.returncode == 0:
            return RenderResult(
                encoder="libx264",
                hwaccel_used=False,
                render_time_sec=round(time.perf_counter() - start, 3),
                ffmpeg_cmd=_join_cmd(fallback_cmd),
                ffmpeg_stderr=f"[xfade_fallback_ok]\n{fallback_proc.stderr}",
                subtitles_burned=subtitles_burned,
            )
        all_stderr.append(f"[xfade_fallback]\n{fallback_proc.stderr}")
        last_proc = fallback_proc
        last_cmd = fallback_cmd

    assert last_proc is not None
    raise ComposeError(
        f"FFmpeg EDL render failed (exit {last_proc.returncode})",
        return_code=last_proc.returncode,
        stderr="\n".join(all_stderr),
        ffmpeg_cmd=_join_cmd(last_cmd),
    )


def _build_edl_ffmpeg_cmd(
    *,
    video_input: Path,
    audio_input: Path,
    output_path: Path,
    filter_complex: str,
    edl_duration_sec: float,
    output_fps: int,
    video_bitrate_kbps: int,
    audio_bitrate_kbps: int,
    encoder: str,
) -> list[str]:
    cmd = [
        "ffmpeg",
        "-i",
        str(video_input),
        "-i",
        str(audio_input),
        "-filter_complex",
        filter_complex,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-r",
        str(output_fps),
        "-fps_mode",
        "cfr",
        "-t",
        f"{edl_duration_sec:.6f}",
        "-c:v",
        encoder,
    ]

    if encoder == "libx264":
        cmd.extend(["-preset", "medium"])

    cmd.extend(
        [
            "-b:v",
            f"{video_bitrate_kbps}k",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            f"{audio_bitrate_kbps}k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            "-y",
            str(output_path),
        ]
    )
    return cmd


def build_filter_graph(
    *,
    plan: OutputPlan,
    audio_filter: str,
    subtitle_path: Path | None = None,
) -> tuple[str, str, bool]:
    video_filters = [f"scale={plan.width}:{plan.height}:flags=lanczos"]
    subtitles_burned = False
    if subtitle_path is not None and subtitle_path.exists():
        if _ffmpeg_has_filter("subtitles"):
            escaped = str(subtitle_path).replace("\\", "\\\\").replace("'", "\\'")
            if subtitle_path.suffix.lower() == ".ass":
                video_filters.append(f"subtitles=filename='{escaped}':original_size=1920x1080")
            else:
                video_filters.append(f"subtitles=filename='{escaped}'")
            subtitles_burned = True
    audio_filters = [audio_filter]
    return ",".join(video_filters), ",".join(audio_filters), subtitles_burned


_FILTER_CACHE: dict[str, bool] = {}


def _ffmpeg_has_filter(name: str) -> bool:
    if name in _FILTER_CACHE:
        return _FILTER_CACHE[name]
    try:
        result = subprocess.run(
            ["ffmpeg", "-filters"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        has_it = any(
            f" {name} " in line or line.strip().startswith(f"{name} ")
            for line in result.stdout.splitlines()
        )
    except (OSError, subprocess.TimeoutExpired):
        has_it = False
    _FILTER_CACHE[name] = has_it
    return has_it


_XFADE_AVAILABLE: bool = _ffmpeg_has_filter("xfade")


def _audio_filter(
    *, video_duration_sec: float, audio_duration_sec: float, pre_mixed: bool = False
) -> str:
    if pre_mixed:
        if audio_duration_sec < video_duration_sec:
            return f"apad=whole_dur={video_duration_sec:.6f},atrim=end={video_duration_sec:.6f},asetpts=PTS-STARTPTS"
        return f"atrim=end={video_duration_sec:.6f},asetpts=PTS-STARTPTS"
    if audio_duration_sec <= video_duration_sec:
        return f"apad=whole_dur={video_duration_sec:.6f}"
    return f"atrim=end={video_duration_sec:.6f}"


def _build_ffmpeg_cmd(
    *,
    video_input: Path,
    audio_input: Path,
    output_path: Path,
    vf_chain: str,
    af_chain: str,
    video_duration_sec: float,
    output_fps: int,
    video_bitrate_kbps: int,
    audio_bitrate_kbps: int,
    encoder: str,
) -> list[str]:
    cmd = [
        "ffmpeg",
        "-i",
        str(video_input),
        "-i",
        str(audio_input),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-vf",
        vf_chain,
        "-af",
        af_chain,
        "-r",
        str(output_fps),
        "-fps_mode",
        "cfr",
        "-t",
        f"{video_duration_sec:.6f}",
        "-c:v",
        encoder,
    ]

    if encoder == "libx264":
        cmd.extend(["-preset", "medium"])

    cmd.extend(
        [
            "-b:v",
            f"{video_bitrate_kbps}k",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            f"{audio_bitrate_kbps}k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            "-y",
            str(output_path),
        ]
    )
    return cmd


def _run_ffmpeg(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _join_cmd(cmd: list[str]) -> str:
    return " ".join(shlex.quote(item) for item in cmd)
