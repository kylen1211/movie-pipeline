# Author: Jimi
"""Stage 6 — Source QC: detect unusable video sequences (credits, endcards, title overlays).

Analyzes existing keyframe images using OpenCV to identify sequences that should
NOT be used as B-roll in the final video. Enriches sequence_index with:

- usable_for_broll (bool): False if any Hard Block reason triggered
- block_reasons (list[str]): Human-readable block reasons
- qc_signals (list[str]): All detected signals (informational, includes soft signals)

Detection strategy (multi-signal, MVP — Hard Block only):
1. Brightness analysis → dark_frame (endcard detection)
2. Edge/text density → high_text_density (credits detection)
3. Duration anomaly → duration_outlier (>60s)
4. Position heuristic → head_position / tail_position
5. Text block detection → title_overlay (head-of-film text)

Decision matrix:
- dark_frame → blocked (endcard_black_background)
- high_text_density + (tail_position OR duration_outlier) → blocked (credits_text_overlay)
- head_position + text_blocks_detected → blocked (title_overlay)
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger("stage6_source_qc")

JsonDict = dict[str, object]

# ---------------------------------------------------------------------------
# Thresholds (tuned on Sintel, conservative for MVP)
# ---------------------------------------------------------------------------
_BRIGHTNESS_DARK_THRESHOLD = 10  # mean grayscale < 10 → dark_frame candidate
_BLACK_PIXEL_COVERAGE = 0.95  # 95%+ pixels < 5 → confirms dark_frame
_TEXT_DENSITY_THRESHOLD = 0.15  # text_coverage > 15% → high_text_density
_DURATION_OUTLIER_SEC = 60.0  # sequence > 60s → duration_outlier
_HEAD_POSITION_PCT = 0.05  # start_sec < 5% of film → head_position
_TAIL_POSITION_PCT = 0.85  # end_sec > 85% of film → tail_position
_TITLE_TEXT_BLOCK_MIN_AREA_PCT = 0.01  # text block area > 1% of frame → significant


def enrich_sequences_with_usability(
    sequences: list[dict[str, Any]],
    keyframes_dir: Path,
    proxy_duration_sec: float,
    *,
    proxy_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Analyze keyframes and enrich each sequence with usability fields.

    Operates in-place on `sequences` and returns the same list.
    Each sequence gains: usable_for_broll, block_reasons, qc_signals.
    """
    total = len(sequences)
    blocked_count = 0

    for seq in sequences:
        signals: list[str] = []
        block_reasons: list[str] = []

        seq_id = str(seq.get("id", "unknown"))
        start_sec = _to_float(seq.get("start_sec"))
        end_sec = _to_float(seq.get("end_sec"))
        duration_sec = _to_float(seq.get("duration_sec"))

        if proxy_duration_sec > 0:
            if start_sec / proxy_duration_sec < _HEAD_POSITION_PCT:
                signals.append("head_position")
            if end_sec / proxy_duration_sec > _TAIL_POSITION_PCT:
                signals.append("tail_position")

        if duration_sec > _DURATION_OUTLIER_SEC:
            signals.append("duration_outlier")

        shot_ids = seq.get("shot_ids", [])
        if not isinstance(shot_ids, list):
            shot_ids = []

        for shot_id in shot_ids:
            if not isinstance(shot_id, str):
                continue
            keyframe_path = keyframes_dir / f"{shot_id}.jpg"
            if not keyframe_path.exists():
                logger.debug("Keyframe not found for %s: %s", shot_id, keyframe_path)
                continue

            frame_signals = _analyze_keyframe(keyframe_path)
            signals.extend(frame_signals)

        signals = list(dict.fromkeys(signals))

        if "dark_frame" in signals:
            block_reasons.append("endcard_black_background")

        if "high_text_density" in signals and (
            "tail_position" in signals or "duration_outlier" in signals
        ):
            block_reasons.append("credits_text_overlay")

        if (
            "head_position" in signals
            and "text_blocks_detected" in signals
            and "high_text_density" in signals
        ):
            trim_sec = _determine_title_trim(
                seq_id=seq_id,
                start_sec=start_sec,
                duration_sec=duration_sec,
                proxy_path=proxy_path,
            )
            remaining = duration_sec - trim_sec
            if remaining >= 5.0:
                seq["trim_head_sec"] = round(trim_sec, 3)
                signals.append("title_overlay_trimmed")
                logger.info(
                    "Title overlay in %s: trimming %.1fs head, %.1fs usable content preserved",
                    seq_id,
                    trim_sec,
                    remaining,
                )
            else:
                block_reasons.append("title_overlay")

        usable = len(block_reasons) == 0

        seq["usable_for_broll"] = usable
        seq["block_reasons"] = block_reasons
        seq["qc_signals"] = signals

        if not usable:
            blocked_count += 1
            logger.info(
                "BLOCKED %s (%.1f-%.1fs, %.1fs): reasons=%s signals=%s",
                seq_id,
                start_sec,
                end_sec,
                duration_sec,
                block_reasons,
                signals,
            )

    logger.info(
        "Source QC complete: %d/%d sequences usable, %d blocked",
        total - blocked_count,
        total,
        blocked_count,
    )
    return sequences


def _analyze_keyframe(keyframe_path: Path) -> list[str]:
    """Run CV analysis on a single keyframe image. Returns detected signals."""
    signals: list[str] = []

    img = cv2.imread(str(keyframe_path))
    if img is None:
        logger.warning("Failed to read keyframe: %s", keyframe_path)
        return signals

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    total_pixels = h * w

    mean_brightness = float(np.mean(gray))
    black_pixel_pct = float(np.sum(gray < 5)) / max(total_pixels, 1)
    if mean_brightness < _BRIGHTNESS_DARK_THRESHOLD and black_pixel_pct > _BLACK_PIXEL_COVERAGE:
        signals.append("dark_frame")
        logger.debug(
            "%s: dark_frame (mean=%.1f, black_pct=%.3f)",
            keyframe_path.name,
            mean_brightness,
            black_pixel_pct,
        )

    text_coverage = _compute_text_coverage(gray)
    if text_coverage > _TEXT_DENSITY_THRESHOLD:
        signals.append("high_text_density")
        logger.debug("%s: high_text_density (coverage=%.3f)", keyframe_path.name, text_coverage)

    text_block_area_pct = _detect_text_blocks(gray, total_pixels)
    if text_block_area_pct > _TITLE_TEXT_BLOCK_MIN_AREA_PCT:
        signals.append("text_blocks_detected")
        logger.debug(
            "%s: text_blocks_detected (area_pct=%.4f)", keyframe_path.name, text_block_area_pct
        )

    return signals


def _compute_text_coverage(gray: np.ndarray) -> float:
    """Compute text-like region coverage using Canny edges + morphological dilation.

    Returns fraction of frame area covered by text-like regions (0.0-1.0).
    """
    h, w = gray.shape[:2]
    total_pixels = h * w
    if total_pixels == 0:
        return 0.0

    edges = cv2.Canny(gray, 50, 150)

    # Dilate to merge nearby text edges into contiguous regions
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 5))
    dilated = cv2.dilate(edges, kernel, iterations=2)

    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    text_area = 0
    for cnt in contours:
        _, _, cw, ch = cv2.boundingRect(cnt)
        aspect_ratio = cw / max(ch, 1)
        # Text regions: wider than tall (1.5 < AR < 30), minimum height 5px
        if 1.5 < aspect_ratio < 30 and ch > 5:
            text_area += cw * ch

    return text_area / total_pixels


def _detect_text_blocks(gray: np.ndarray, total_pixels: int) -> float:
    """Detect prominent text blocks on uniform backgrounds.

    Used primarily for title overlay detection at head-of-film.
    Returns total text block area as fraction of frame (0.0-1.0).
    """
    if total_pixels == 0:
        return 0.0

    binary = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, -10
    )

    # Morphological close→open to merge character strokes into text blocks
    kernel_close = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 7))
    closed = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel_close)

    kernel_open = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    opened = cv2.morphologyEx(closed, cv2.MORPH_OPEN, kernel_open)

    contours, _ = cv2.findContours(opened, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    h, w = gray.shape[:2]
    text_block_area = 0

    for cnt in contours:
        _, _, cw, ch = cv2.boundingRect(cnt)
        area = cw * ch
        area_pct = area / total_pixels

        if area_pct < 0.005:
            continue
        if area_pct > 0.5:
            continue

        aspect = cw / max(ch, 1)
        if aspect < 1.0:
            continue

        if cw > w * 0.95 and ch > h * 0.95:
            continue

        text_block_area += area

    return text_block_area / total_pixels


def _determine_title_trim(
    *,
    seq_id: str,
    start_sec: float,
    duration_sec: float,
    proxy_path: Path | None,
) -> float:
    """Determine how many seconds to trim from a title-overlay sequence.

    Attempts multi-frame sampling via ffmpeg to find the precise moment text
    disappears. Falls back to a conservative blind estimate on failure.
    """
    blind_estimate = min(10.0, duration_sec * 0.3)

    if proxy_path is None or not proxy_path.exists():
        logger.debug("%s: no proxy video, using blind estimate %.1fs", seq_id, blind_estimate)
        return blind_estimate

    sample_pcts = (0.10, 0.25, 0.50, 0.75)
    sample_times = [start_sec + duration_sec * pct for pct in sample_pcts]
    last_text_time: float | None = None

    for sample_time in sample_times:
        frame = _extract_frame_at_time(proxy_path, sample_time)
        if frame is None:
            logger.debug(
                "%s: ffmpeg failed at %.1fs, falling back to blind estimate", seq_id, sample_time
            )
            return blind_estimate

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape[:2]
        total_pixels = h * w

        text_block_pct = _detect_text_blocks(gray, total_pixels)
        text_coverage = _compute_text_coverage(gray)

        has_text = (
            text_block_pct > _TITLE_TEXT_BLOCK_MIN_AREA_PCT
            or text_coverage > _TEXT_DENSITY_THRESHOLD
        )
        if has_text:
            last_text_time = sample_time
            logger.debug(
                "%s: text present at %.1fs (block=%.4f, coverage=%.3f)",
                seq_id,
                sample_time,
                text_block_pct,
                text_coverage,
            )
        else:
            logger.debug(
                "%s: text absent at %.1fs (block=%.4f, coverage=%.3f)",
                seq_id,
                sample_time,
                text_block_pct,
                text_coverage,
            )

    if last_text_time is None:
        # Text was not detected in any sample — use minimal trim
        trim_sec = min(2.0, duration_sec * 0.1)
        logger.info(
            "%s: multi-frame found no text in samples, minimal trim %.1fs", seq_id, trim_sec
        )
        return trim_sec

    # trim_sec = (last text time relative to sequence start) + 1.0s safety margin
    trim_sec = (last_text_time - start_sec) + 1.0
    trim_sec = min(trim_sec, duration_sec * 0.8)  # never trim more than 80%
    logger.info(
        "%s: multi-frame detected text until %.1fs, trim=%.1fs",
        seq_id,
        last_text_time,
        trim_sec,
    )
    return trim_sec


def _extract_frame_at_time(proxy_path: Path, time_sec: float) -> np.ndarray | None:
    """Extract a single frame from proxy video at the given timestamp via ffmpeg.

    Returns the frame as a BGR numpy array, or None on failure.
    Uses a 5s timeout per frame extraction.
    """
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        cmd = [
            "ffmpeg",
            "-ss",
            f"{time_sec:.3f}",
            "-i",
            str(proxy_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            "-y",
            str(tmp_path),
        ]
        subprocess.run(
            cmd,
            capture_output=True,
            timeout=5,
            check=True,
        )
        if not tmp_path.exists() or tmp_path.stat().st_size == 0:
            return None
        frame = cv2.imread(str(tmp_path))
        return frame
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError, OSError) as exc:
        logger.debug("ffmpeg frame extraction failed at %.1fs: %s", time_sec, exc)
        return None
    finally:
        # Clean up temp file — never pollute keyframes/
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _to_float(value: object, default: float = 0.0) -> float:
    """Safe float conversion matching run.py conventions."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default
