from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

JsonDict = dict[str, object]

_DURATION_THRESHOLD_PCT = 30


class QcError(RuntimeError):
    stderr: str

    def __init__(self, message: str, *, stderr: str = "") -> None:
        super().__init__(message)
        self.stderr = stderr


@dataclass(slots=True)
class QcResult:
    report: JsonDict
    overall: str
    failed_checks: list[str]
    output_duration_sec: float
    duration_drift_sec: float
    integrated_lufs: float
    true_peak_dbtp: float
    loudness_range_lu: float


def run_qc(
    *,
    output_video: Path,
    expected_duration_sec: float,
    target_lufs: float,
    encoder: str,
    render_time_sec: float,
    edl_data: JsonDict | None = None,
) -> QcResult:
    probe_data = _probe_streams(output_video)
    streams = _as_list(probe_data.get("streams"))
    format_data = _as_dict(probe_data.get("format"))

    has_video = any(_read_str(item.get("codec_type")) == "video" for item in streams)
    has_audio = any(_read_str(item.get("codec_type")) == "audio" for item in streams)
    playable_passed = has_video and has_audio

    actual_duration_sec = _read_float(format_data.get("duration"))
    if actual_duration_sec <= 0:
        for stream in streams:
            if _read_str(stream.get("codec_type")) == "video":
                actual_duration_sec = _read_float(stream.get("duration"))
                break

    drift_sec = actual_duration_sec - expected_duration_sec
    allowed_drift_sec = expected_duration_sec * (_DURATION_THRESHOLD_PCT / 100.0)
    duration_passed = abs(drift_sec) <= allowed_drift_sec

    loudness = _measure_loudnorm(output_video)
    integrated_lufs = loudness["integrated_lufs"]
    true_peak_dbtp = loudness["true_peak_dbtp"]
    loudness_range_lu = loudness["loudness_range_lu"]
    loudness_passed = -16.0 <= integrated_lufs <= -12.0 and true_peak_dbtp <= -1.0

    checks: JsonDict = {
        "playable": {
            "passed": playable_passed,
            "detail": "ffprobe reads video and audio streams",
        },
        "duration": {
            "passed": duration_passed,
            "expected_sec": expected_duration_sec,
            "actual_sec": actual_duration_sec,
            "drift_sec": drift_sec,
            "threshold_pct": _DURATION_THRESHOLD_PCT,
        },
        "loudness": {
            "passed": loudness_passed,
            "integrated_lufs": integrated_lufs,
            "true_peak_dbtp": true_peak_dbtp,
            "loudness_range_lu": loudness_range_lu,
            "target_lufs": target_lufs,
            "acceptable_range": [-16, -12],
            "measured_by": "loudnorm@measure_only",
        },
    }

    # Stream sync check — detect video/audio stream duration mismatch — Jimi
    stream_sync = _check_stream_sync(streams)
    checks["stream_sync"] = stream_sync

    if edl_data is not None:
        ending_coverage = _check_ending_coverage(edl_data)
        checks["ending_coverage"] = ending_coverage

    # Clip diversity check (WARN-only, never blocks render) — Jimi
    if edl_data is not None:
        diversity_result = _check_clip_diversity(edl_data)
        checks["clip_diversity"] = diversity_result
        checks["semantic_evidence"] = _check_semantic_evidence(edl_data)

    failed_checks = [
        name
        for name in ("playable", "duration", "loudness", "stream_sync", "ending_coverage")
        if not _check_passed(checks, name)
    ]
    overall = "pass" if not failed_checks else "fail"

    report: JsonDict = {
        "version": "0.1",
        "checks": checks,
        "overall": overall,
        "encoder": encoder,
        "render_time_sec": render_time_sec,
    }

    return QcResult(
        report=report,
        overall=overall,
        failed_checks=failed_checks,
        output_duration_sec=actual_duration_sec,
        duration_drift_sec=drift_sec,
        integrated_lufs=integrated_lufs,
        true_peak_dbtp=true_peak_dbtp,
        loudness_range_lu=loudness_range_lu,
    )


def _probe_streams(path: Path) -> JsonDict:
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
        raise QcError(
            f"ffprobe failed ({completed.returncode}) for {path}",
            stderr=completed.stderr.strip(),
        )
    try:
        payload = cast(object, json.loads(completed.stdout))
    except json.JSONDecodeError as exc:
        raise QcError(f"ffprobe output is not valid JSON: {exc}", stderr=completed.stderr) from exc
    if not isinstance(payload, dict):
        raise QcError("ffprobe output must be a JSON object", stderr=completed.stderr)
    return cast(JsonDict, payload)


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
            stderr=completed.stderr.strip(),
        )

    payload = _extract_loudnorm_json(completed.stderr)
    return {
        "integrated_lufs": _to_float(payload.get("input_i")),
        "true_peak_dbtp": _to_float(payload.get("input_tp")),
        "loudness_range_lu": _to_float(payload.get("input_lra")),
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


def _check_stream_sync(streams: list[JsonDict]) -> JsonDict:
    """Detect video/audio stream duration mismatch. Hard fail if drift > 0.5s. — Jimi"""
    _MAX_DRIFT_SEC = 0.5

    video_dur = 0.0
    audio_dur = 0.0
    video_found = False
    audio_found = False

    for s in streams:
        codec_type = _read_str(s.get("codec_type"))
        if codec_type == "video" and not video_found:
            video_dur = _read_float(s.get("duration"))
            video_found = True
        elif codec_type == "audio" and not audio_found:
            audio_dur = _read_float(s.get("duration"))
            audio_found = True

    if not video_found or not audio_found:
        return {
            "passed": False,
            "detail": f"missing stream: video={'found' if video_found else 'missing'}, audio={'found' if audio_found else 'missing'}",
            "video_duration_sec": video_dur,
            "audio_duration_sec": audio_dur,
            "drift_sec": 0.0,
            "max_drift_sec": _MAX_DRIFT_SEC,
        }

    drift_sec = round(abs(video_dur - audio_dur), 6)
    passed = drift_sec <= _MAX_DRIFT_SEC

    return {
        "passed": passed,
        "video_duration_sec": round(video_dur, 6),
        "audio_duration_sec": round(audio_dur, 6),
        "drift_sec": drift_sec,
        "max_drift_sec": _MAX_DRIFT_SEC,
        "detail": f"stream drift {drift_sec:.3f}s {'<=' if passed else '>'} {_MAX_DRIFT_SEC}s",
    }


def _check_clip_diversity(edl_data: JsonDict) -> JsonDict:
    """Compute clip diversity metrics from EDL video track. WARN-only. — Jimi"""
    tracks = _as_dict(edl_data.get("tracks"))
    video_clips = _as_list(tracks.get("video"))
    if not video_clips:
        return {"passed": True, "detail": "no video clips in EDL", "warn": False}

    in_points = [_read_float(c.get("in_point")) for c in video_clips]
    out_points = [_read_float(c.get("out_point")) for c in video_clips]
    if not in_points:
        return {"passed": True, "detail": "empty EDL", "warn": False}

    source_min = min(in_points)
    source_max = max(out_points)
    source_span_sec = source_max - source_min

    actual_duration = _read_float(edl_data.get("actual_duration_sec"))
    total_source_duration = _read_float(edl_data.get("target_duration_sec"))
    ref_duration = max(actual_duration, total_source_duration, 1.0)

    source_span_pct = round(source_span_sec / ref_duration * 100.0, 1) if ref_duration > 0 else 0.0

    window_size = 10.0
    windows: set[int] = set()
    for inp, outp in zip(in_points, out_points):
        w_start = int(inp // window_size)
        w_end = int(outp // window_size)
        for w in range(w_start, w_end + 1):
            windows.add(w)
    unique_windows = len(windows)

    same_window_count: dict[int, float] = {}
    for inp, outp in zip(in_points, out_points):
        w = int((inp + outp) / 2.0 // window_size)
        same_window_count[w] = same_window_count.get(w, 0.0) + (outp - inp)
    total_clip_dur = sum(outp - inp for inp, outp in zip(in_points, out_points))
    max_window_pct = (
        round(max(same_window_count.values()) / total_clip_dur * 100.0, 1)
        if total_clip_dur > 0 and same_window_count
        else 0.0
    )

    warn = source_span_pct < 20.0 or max_window_pct > 50.0
    detail_parts: list[str] = []
    if source_span_pct < 20.0:
        detail_parts.append(f"source_span_pct={source_span_pct}% < 20%")
    if max_window_pct > 50.0:
        detail_parts.append(f"max_window_pct={max_window_pct}% > 50%")

    return {
        "passed": True,
        "warn": warn,
        "source_span_pct": source_span_pct,
        "unique_windows": unique_windows,
        "max_window_pct": max_window_pct,
        "detail": "; ".join(detail_parts) if detail_parts else "clip diversity acceptable",
    }


def _check_ending_coverage(edl_data: JsonDict) -> JsonDict:
    _MAX_ALLOWED_GAP_SEC = 90.0

    validation = _as_dict(edl_data.get("validation"))
    trailing_gap_sec = _read_float(validation.get("trailing_source_gap_sec"))
    max_source_gap_sec = _read_float(validation.get("max_source_gap_sec"))
    source_end_sec = _read_float(validation.get("source_end_sec"))
    effective_total_duration_sec = _read_float(validation.get("effective_total_duration_sec"))

    detail_parts: list[str] = []
    if trailing_gap_sec > _MAX_ALLOWED_GAP_SEC:
        detail_parts.append(
            f"trailing_source_gap_sec={trailing_gap_sec:.3f}s > {_MAX_ALLOWED_GAP_SEC:.1f}s"
        )

    passed = not detail_parts
    return {
        "passed": passed,
        "trailing_source_gap_sec": trailing_gap_sec,
        "max_source_gap_sec": max_source_gap_sec,
        "source_end_sec": source_end_sec,
        "effective_total_duration_sec": effective_total_duration_sec,
        "max_allowed_gap_sec": _MAX_ALLOWED_GAP_SEC,
        "detail": "; ".join(detail_parts) if detail_parts else "ending coverage acceptable",
    }


def _check_semantic_evidence(edl_data: JsonDict) -> JsonDict:
    validation = _as_dict(edl_data.get("validation"))
    chapters = _as_list(edl_data.get("chapters"))
    warnings: list[str] = []
    evidence_items: list[str] = []

    leading_gap = _read_float(validation.get("leading_source_gap_sec"))
    trailing_gap = _read_float(validation.get("trailing_source_gap_sec"))
    if leading_gap > 20.0:
        item = f"leading_source_gap_sec={leading_gap:.3f}s (>20s)"
        warnings.append(item)
        evidence_items.append(item)
    if trailing_gap > 20.0:
        item = f"trailing_source_gap_sec={trailing_gap:.3f}s (>20s)"
        warnings.append(item)
        evidence_items.append(item)
    if len(chapters) > 0 and any(
        _read_float(ch.get("avg_shot_duration_sec")) <= 0 for ch in chapters
    ):
        item = "chapter_avg_shot_duration_missing"
        warnings.append(item)
        evidence_items.append(item)

    detail = "no semantic evidence warnings"
    if evidence_items:
        detail = "semantic evidence: " + "; ".join(evidence_items)

    return {
        "passed": True,
        "warn": len(warnings) > 0,
        "evidence_count": len(warnings),
        "detail": detail,
    }


def _check_passed(checks: JsonDict, name: str) -> bool:
    item = checks.get(name)
    if not isinstance(item, dict):
        return False
    item_dict = cast(JsonDict, item)
    return bool(item_dict.get("passed"))


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


def _as_list(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    items: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            items.append(cast(JsonDict, item))
    return items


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
