from __future__ import annotations

# Author: Jimi

import logging
import math
from typing import cast

JsonDict = dict[str, object]


def build_narration_track(
    *,
    segments: list[JsonDict],
    narration_clip_ref: str,
    logger: logging.Logger,
) -> list[JsonDict]:
    """Build narration track clips from voiceover timestamps."""
    clips: list[JsonDict] = []
    for seg in segments:
        seg_id = str(seg.get("id", ""))
        offset = round(_as_float(seg.get("offset_sec")), 3)
        duration = round(_as_float(seg.get("duration_sec")), 3)
        if duration <= 0.0:
            logger.warning("Segment %s has zero duration, skipping narration clip", seg_id)
            continue
        clips.append(
            {
                "track_id": "narration",
                "clip_ref": narration_clip_ref,
                "in_point": offset,
                "out_point": round(offset + duration, 3),
                "timeline_start": offset,
                "timeline_end": round(offset + duration, 3),
                "transition": {"type": "cut", "duration": 0.0},
                "narration_anchor": seg_id,
                "chapter_id": str(seg.get("chapter_id", "")),
                "volume_db": 0.0,
            }
        )
    return clips


def build_video_track(
    *,
    chapters: list[JsonDict],
    proxy_path: str,
    proxy_duration_sec: float,
    cut_offset_sec: float,
    logger: logging.Logger,
) -> list[JsonDict]:
    """Build video track clips from chapter shots and segment timing."""
    _ = logger
    all_clips: list[JsonDict] = []

    for chapter in chapters:
        chapter_id = str(chapter.get("chapter_id", ""))
        segs = cast(list[JsonDict], chapter.get("segments", []))
        shots = cast(list[JsonDict], chapter.get("shots", []))
        segment_shots_map = _as_dict_of_lists(chapter.get("segment_shots_map"))

        if not segs or not shots:
            continue

        seg_total_duration = sum(_as_float(s.get("duration_sec")) for s in segs)
        if seg_total_duration <= 0.0:
            continue

        shot_idx = 0

        for seg in segs:
            seg_id = str(seg.get("id", ""))
            seg_offset = _as_float(seg.get("offset_sec"))
            seg_duration = _as_float(seg.get("duration_sec"))
            if seg_duration <= 0.0:
                continue

            seg_shots = segment_shots_map.get(seg_id, [])
            if seg_shots:
                seg_shots = list(seg_shots)
            else:
                seg_proportion = seg_duration / seg_total_duration
                seg_shot_count = max(1, round(len(shots) * seg_proportion))
                seg_shots = shots[shot_idx : shot_idx + seg_shot_count]
                shot_idx += seg_shot_count

            if not seg_shots:
                seg_shots = shots[-1:] if shots else []
            if not seg_shots:
                continue

            slot_hint_sec = seg_duration / max(1, len(seg_shots))
            seg_shots = _expand_long_source_windows(seg_shots, slot_hint_sec=slot_hint_sec)

            cut_points = _compute_cut_points(
                seg=seg,
                shot_count=len(seg_shots),
                cut_offset_sec=cut_offset_sec,
            )

            for i, shot in enumerate(seg_shots):
                tl_start = round(cut_points[i], 3)
                tl_end = (
                    round(cut_points[i + 1], 3)
                    if i + 1 < len(cut_points)
                    else round(seg_offset + seg_duration, 3)
                )
                clip_duration = tl_end - tl_start
                if clip_duration <= 0.0:
                    continue

                source_in = _as_float(shot.get("in_point"))
                source_out = _as_float(shot.get("out_point"))
                source_dur = source_out - source_in

                if source_dur <= 0.0:
                    source_in = 0.0
                    source_out = clip_duration
                else:
                    effective_dur = min(source_dur, clip_duration)
                    next_source_in = None
                    if i + 1 < len(seg_shots):
                        next_source_in = _as_float(seg_shots[i + 1].get("in_point"))
                    bridge_boundary = _read_bridge_boundary(shot)
                    prefer_tail_excerpt = bridge_boundary == "tail"
                    prefer_head_excerpt = bridge_boundary == "head"
                    if source_dur > effective_dur + 0.001 and prefer_tail_excerpt:
                        source_in = round(max(source_in, source_out - effective_dur), 3)
                    elif (
                        source_dur > effective_dur + 0.001
                        and not prefer_head_excerpt
                        and (next_source_in is None or next_source_in > source_out + 0.001)
                    ):
                        source_in = round(max(source_in, source_out - effective_dur), 3)
                    source_out = round(source_in + effective_dur, 3)

                shot_sentence_aligned = bool(shot.get("sentence_aligned"))
                shot_target_duration_sec = _as_float(shot.get("target_duration_sec"))
                shot_index = _as_int(shot.get("segment_shot_index"), default=-1)
                video_clips = _apply_proxy_looping(
                    source_in=source_in,
                    source_out=source_out,
                    tl_start=tl_start,
                    proxy_path=proxy_path,
                    proxy_duration_sec=proxy_duration_sec,
                    seg_id=seg_id,
                    chapter_id=chapter_id,
                    sentence_aligned=shot_sentence_aligned,
                    target_duration_sec=shot_target_duration_sec,
                    segment_shot_index=shot_index,
                )
                all_clips.extend(video_clips)

    all_clips.sort(key=lambda c: _as_float(c.get("timeline_start")))
    _enforce_clip_duration_bounds(all_clips)
    return all_clips


_MIN_FINAL_CLIP_SEC = 2.0
_MAX_FINAL_CLIP_SEC = 7.0
_MAX_CONSECUTIVE_SAME = 3
_JITTER_SEC = 0.35


def _enforce_clip_duration_bounds(clips: list[JsonDict]) -> None:
    """Merge clips shorter than _MIN_FINAL_CLIP_SEC into a neighbor, split
    clips longer than _MAX_FINAL_CLIP_SEC, then jitter cut points to break
    consecutive same-duration runs (tolerance 0.5s).  Mutates *clips* in-place.
    — Jimi"""
    if len(clips) < 2:
        return

    # Pass 1: merge short clips
    i = 0
    while i < len(clips):
        dur = _as_float(clips[i].get("timeline_end")) - _as_float(clips[i].get("timeline_start"))
        if dur < _MIN_FINAL_CLIP_SEC and len(clips) > 1:
            if i + 1 < len(clips):
                neighbor = clips[i + 1]
                neighbor["timeline_start"] = clips[i]["timeline_start"]
                neighbor["in_point"] = clips[i]["in_point"]
                clips.pop(i)
            elif i > 0:
                neighbor = clips[i - 1]
                neighbor["timeline_end"] = clips[i]["timeline_end"]
                neighbor["out_point"] = clips[i]["out_point"]
                clips.pop(i)
            else:
                i += 1
            continue
        i += 1

    # Pass 2: split long clips (use asymmetric split to avoid equal halves)
    i = 0
    while i < len(clips):
        tl_start = _as_float(clips[i].get("timeline_start"))
        tl_end = _as_float(clips[i].get("timeline_end"))
        dur = tl_end - tl_start
        if dur > _MAX_FINAL_CLIP_SEC:
            # Split at 45% instead of 50% to produce unequal halves — Jimi
            split_ratio = 0.45
            split_tl = round(tl_start + dur * split_ratio, 3)
            src_in = _as_float(clips[i].get("in_point"))
            src_out = _as_float(clips[i].get("out_point"))
            src_dur = src_out - src_in
            split_src = round(src_in + src_dur * split_ratio, 3)

            new_clip: JsonDict = {}
            for k, v in clips[i].items():
                new_clip[k] = v
            new_clip["timeline_start"] = split_tl
            new_clip["in_point"] = split_src

            clips[i]["timeline_end"] = split_tl
            clips[i]["out_point"] = split_src

            clips.insert(i + 1, new_clip)
            continue
        i += 1

    # Pass 3: break consecutive same-duration runs by jittering cut points.
    # Two durations are "same" when |d1 - d2| < 0.5s (matches validator metric).
    _break_consecutive_same_duration_runs(clips)


def _break_consecutive_same_duration_runs(clips: list[JsonDict]) -> None:
    """Shift internal cut points to ensure no more than _MAX_CONSECUTIVE_SAME
    consecutive clips share the same duration (within 0.5s tolerance).
    Mutates *clips* in-place. — Jimi"""
    if len(clips) < _MAX_CONSECUTIVE_SAME + 1:
        return

    _SAME_TOL = 0.5

    for _iteration in range(3):
        durations = [
            _as_float(c.get("timeline_end")) - _as_float(c.get("timeline_start")) for c in clips
        ]
        runs = _find_same_duration_runs(durations, _SAME_TOL)
        if not runs:
            break

        for run_start, run_len in runs:
            _jitter_run(clips, run_start, run_len)


def _find_same_duration_runs(durations: list[float], tolerance: float) -> list[tuple[int, int]]:
    """Return (start_index, length) for runs exceeding _MAX_CONSECUTIVE_SAME."""
    runs: list[tuple[int, int]] = []
    i = 0
    while i < len(durations):
        j = i + 1
        while j < len(durations) and abs(durations[j] - durations[j - 1]) < tolerance:
            j += 1
        run_len = j - i
        if run_len > _MAX_CONSECUTIVE_SAME:
            runs.append((i, run_len))
        i = j
    return runs


def _jitter_run(clips: list[JsonDict], run_start: int, run_len: int) -> None:
    """Shift cut points within a run to break duration uniformity.
    Every 3rd internal boundary is shifted by _JITTER_SEC, alternating
    direction, while keeping clips within _MIN/_MAX bounds. — Jimi"""
    for k in range(_MAX_CONSECUTIVE_SAME - 1, run_len - 1, _MAX_CONSECUTIVE_SAME):
        idx = run_start + k
        if idx <= 0 or idx >= len(clips):
            continue

        prev_clip = clips[idx - 1]
        curr_clip = clips[idx]

        prev_start = _as_float(prev_clip.get("timeline_start"))
        boundary = _as_float(curr_clip.get("timeline_start"))
        curr_end = _as_float(curr_clip.get("timeline_end"))

        sign = 1.0 if (k // _MAX_CONSECUTIVE_SAME) % 2 == 0 else -1.0
        shift = _JITTER_SEC * sign

        new_boundary = boundary + shift
        prev_dur_new = new_boundary - prev_start
        curr_dur_new = curr_end - new_boundary

        if prev_dur_new < _MIN_FINAL_CLIP_SEC or curr_dur_new < _MIN_FINAL_CLIP_SEC:
            continue
        if prev_dur_new > _MAX_FINAL_CLIP_SEC or curr_dur_new > _MAX_FINAL_CLIP_SEC:
            continue

        new_boundary = round(new_boundary, 3)
        prev_clip["timeline_end"] = new_boundary

        prev_src_in = _as_float(prev_clip.get("in_point"))
        prev_clip["out_point"] = round(prev_src_in + (new_boundary - prev_start), 3)

        curr_clip["timeline_start"] = new_boundary
        curr_src_out = _as_float(curr_clip.get("out_point"))
        curr_clip["in_point"] = round(curr_src_out - (curr_end - new_boundary), 3)


def fill_video_gaps(
    *,
    video_clips: list[JsonDict],
    proxy_path: str,
    proxy_duration_sec: float,
    logger: logging.Logger,
) -> int:
    """Fill gaps between video clips by extending the preceding clip.
    Returns the number of gaps filled. Mutates video_clips in-place."""
    if not video_clips:
        return 0

    video_clips.sort(key=lambda c: _as_float(c.get("timeline_start")))
    gaps_filled = 0

    first_clip = video_clips[0]
    first_start = _as_float(first_clip.get("timeline_start"))
    if first_start > 0.001:
        lead_gap = round(first_start, 3)
        prepend_clip: JsonDict = {
            "track_id": "video",
            "clip_ref": proxy_path,
            "in_point": 0.0,
            "out_point": _wrapped_out_point(0.0, lead_gap, proxy_duration_sec),
            "timeline_start": 0.0,
            "timeline_end": lead_gap,
            "transition": {"type": "cut", "duration": 0.0},
            "narration_anchor": str(first_clip.get("narration_anchor", "")),
            "chapter_id": str(first_clip.get("chapter_id", "")),
            "volume_db": _as_float(first_clip.get("volume_db")),
        }
        video_clips.insert(0, prepend_clip)
        gaps_filled += 1
        logger.info("Filled leading video gap by prepending %.3fs clip", lead_gap)

    idx = 0
    while idx + 1 < len(video_clips):
        prev_clip = video_clips[idx]
        next_clip = video_clips[idx + 1]
        prev_end = _as_float(prev_clip.get("timeline_end"))
        next_start = _as_float(next_clip.get("timeline_start"))
        gap = next_start - prev_end
        if gap > 0.001:
            extended_tl_end = round(prev_end + gap, 3)
            prev_clip["timeline_end"] = extended_tl_end

            prev_out = _as_float(prev_clip.get("out_point"))
            prev_clip["out_point"] = _wrapped_out_point(prev_out, gap, proxy_duration_sec)

            gaps_filled += 1
            logger.info(
                "Filled video gap between clips %d and %d by extending %.3fs",
                idx,
                idx + 1,
                gap,
            )
        idx += 1

    video_clips.sort(key=lambda c: _as_float(c.get("timeline_start")))
    return gaps_filled


def clamp_clips_to_narration(
    *,
    video_clips: list[JsonDict],
    narration_clips: list[JsonDict],
    logger: logging.Logger,
) -> int:
    """Clamp video clips so they don't exceed their narration segment boundaries.
    Fixes overlapping clips caused by source durations exceeding timeline windows. — Jimi"""
    seg_bounds: dict[str, tuple[float, float]] = {}
    for nc in narration_clips:
        anchor = str(nc.get("narration_anchor", ""))
        if not anchor:
            continue
        nc_start = _as_float(nc.get("timeline_start"))
        nc_end = _as_float(nc.get("timeline_end"))
        if anchor in seg_bounds:
            old_s, old_e = seg_bounds[anchor]
            seg_bounds[anchor] = (min(old_s, nc_start), max(old_e, nc_end))
        else:
            seg_bounds[anchor] = (nc_start, nc_end)

    fixes = 0
    for clip in video_clips:
        anchor = str(clip.get("narration_anchor", ""))
        if anchor not in seg_bounds:
            continue
        seg_start, seg_end = seg_bounds[anchor]
        tl_start = _as_float(clip.get("timeline_start"))
        tl_end = _as_float(clip.get("timeline_end"))

        clamped_start = max(tl_start, seg_start)
        clamped_end = min(tl_end, seg_end)

        if clamped_end <= clamped_start:
            clamped_start = tl_start
            clamped_end = tl_start + 0.001

        if abs(clamped_start - tl_start) > 0.001 or abs(clamped_end - tl_end) > 0.001:
            new_dur = clamped_end - clamped_start
            clip["timeline_start"] = round(clamped_start, 3)
            clip["timeline_end"] = round(clamped_end, 3)
            src_in = _as_float(clip.get("in_point"))
            clip["out_point"] = round(src_in + new_dur, 3)
            fixes += 1

    if fixes > 0:
        video_clips.sort(key=lambda c: _as_float(c.get("timeline_start")))
        _remove_overlapping_clips(video_clips)
        logger.info("Clamped %d clips to narration segment boundaries", fixes)

    return fixes


def _remove_overlapping_clips(clips: list[JsonDict]) -> None:
    """Fix overlaps by trimming the start of the later clip."""
    i = 1
    while i < len(clips):
        prev_end = _as_float(clips[i - 1].get("timeline_end"))
        cur_start = _as_float(clips[i].get("timeline_start"))
        cur_end = _as_float(clips[i].get("timeline_end"))
        if cur_start < prev_end - 0.001:
            overlap = prev_end - cur_start
            new_start = round(prev_end, 3)
            if new_start >= cur_end - 0.001:
                _ = clips.pop(i)
                continue
            clips[i]["timeline_start"] = new_start
            src_in = _as_float(clips[i].get("in_point"))
            clips[i]["in_point"] = round(src_in + overlap, 3)
        i += 1


def split_long_clips(
    *,
    video_clips: list[JsonDict],
    max_shot_duration_sec: float,
    proxy_duration_sec: float,
    logger: logging.Logger,
) -> int:
    """Split video clips exceeding max_shot_duration_sec into equal sub-clips.
    Prevents rhythm adjustments from failing on oversized clips.
    Returns number of splits performed. Mutates video_clips in-place. — Jimi"""
    splits = 0
    i = 0
    while i < len(video_clips):
        clip = video_clips[i]
        tl_start = _as_float(clip.get("timeline_start"))
        tl_end = _as_float(clip.get("timeline_end"))
        dur = tl_end - tl_start
        if dur <= max_shot_duration_sec:
            i += 1
            continue

        n_parts = max(2, math.ceil(dur / max_shot_duration_sec))
        part_dur = dur / n_parts
        src_in = _as_float(clip.get("in_point"))
        src_out = _as_float(clip.get("out_point"))
        src_dur = src_out - src_in
        src_part = src_dur / n_parts
        clip_target_duration = _as_float(clip.get("target_duration_sec"))

        new_clips: list[JsonDict] = []
        for p in range(n_parts):
            p_tl_start = round(tl_start + p * part_dur, 3)
            p_tl_end = (
                round(tl_start + (p + 1) * part_dur, 3) if p < n_parts - 1 else round(tl_end, 3)
            )
            p_src_in = round(src_in + p * src_part, 3)
            p_src_out = (
                round(src_in + (p + 1) * src_part, 3) if p < n_parts - 1 else round(src_out, 3)
            )
            part_tl_dur = max(0.001, p_tl_end - p_tl_start)
            target_part = 0.0
            if clip_target_duration > 0.0 and dur > 0.0:
                target_part = round(clip_target_duration * (part_tl_dur / dur), 3)

            if proxy_duration_sec > 0.0:
                p_src_in = round(p_src_in % proxy_duration_sec, 3)
                p_src_out = round(p_src_in + (p_tl_end - p_tl_start), 3)
                if p_src_out > proxy_duration_sec:
                    p_src_out = round(proxy_duration_sec, 3)

            sub_clip: JsonDict = {
                "track_id": str(clip.get("track_id", "video")),
                "clip_ref": str(clip.get("clip_ref", "")),
                "in_point": p_src_in,
                "out_point": p_src_out,
                "timeline_start": p_tl_start,
                "timeline_end": p_tl_end,
                "transition": {"type": "cut", "duration": 0.0},
                "narration_anchor": str(clip.get("narration_anchor", "")),
                "chapter_id": str(clip.get("chapter_id", "")),
                "volume_db": _as_float(clip.get("volume_db")),
            }
            if clip.get("sentence_aligned"):
                sub_clip["sentence_aligned"] = True
            if "segment_shot_index" in clip:
                sub_clip["segment_shot_index"] = clip.get("segment_shot_index")
            if target_part > 0.0:
                sub_clip["target_duration_sec"] = target_part
            new_clips.append(sub_clip)

        video_clips[i : i + 1] = new_clips
        splits += 1
        logger.info(
            "Split clip at tl=%.3f (%.3fs) into %d parts of ~%.3fs",
            tl_start,
            dur,
            n_parts,
            part_dur,
        )
        i += n_parts

    video_clips.sort(key=lambda c: _as_float(c.get("timeline_start")))
    return splits


def _compute_cut_points(
    *,
    seg: JsonDict,
    shot_count: int,
    cut_offset_sec: float,
) -> list[float]:
    seg_offset = _as_float(seg.get("offset_sec"))
    seg_duration = _as_float(seg.get("duration_sec"))
    seg_end = seg_offset + seg_duration

    MIN_CLIP_SEC = 2.0
    MAX_CLIP_SEC = 7.0

    sentences = seg.get("sentences")
    if isinstance(sentences, list) and len(sentences) >= 1:
        sent_list: list[tuple[float, float]] = []
        for s in sentences:
            if isinstance(s, dict):
                s_offset = _as_float(s.get("offset_sec") or 0.0)
                s_dur = _as_float(s.get("duration_sec") or 0.0)
                sent_list.append((s_offset, s_dur))

        if sent_list:
            points: list[float] = []
            group_start = seg_offset
            group_dur = 0.0

            for i, (s_offset, s_dur) in enumerate(sent_list):
                sent_end = s_offset + s_dur
                group_dur += s_dur
                is_last = i == len(sent_list) - 1

                if group_dur >= MIN_CLIP_SEC or is_last:
                    cut_pt = min(sent_end + cut_offset_sec, seg_end)
                    remaining = seg_end - cut_pt
                    if not is_last and remaining < MIN_CLIP_SEC:
                        continue
                    if cut_pt > group_start + 0.1:
                        points.append(round(cut_pt, 3))
                    group_start = cut_pt
                    group_dur = 0.0

            final_points: list[float] = [seg_offset]
            for pt in points:
                last = final_points[-1]
                gap = pt - last
                if gap > MAX_CLIP_SEC:
                    n_splits = max(2, int(gap / MAX_CLIP_SEC) + 1)
                    sub_dur = gap / n_splits
                    for j in range(1, n_splits):
                        final_points.append(round(last + j * sub_dur, 3))
                final_points.append(pt)

            if final_points[-1] < seg_end - 0.1:
                final_points.append(round(seg_end, 3))

            # Ensure exactly shot_count+1 points so callers can index [i] and [i+1]
            # for each shot.  Sentence grouping may produce more or fewer segments
            # than the upstream shot_count; reconcile here. — Jimi
            target_len = shot_count + 1
            if len(final_points) == target_len:
                return final_points

            if len(final_points) > target_len:
                # More cut points than needed — remove the smallest inter-cut gaps
                # to merge adjacent segments until we hit the target count.
                while len(final_points) > target_len:
                    min_gap = float("inf")
                    min_idx = 1  # never remove index 0 (segment start)
                    for j in range(1, len(final_points) - 1):
                        gap = final_points[j + 1] - final_points[j - 1]
                        internal_gap = final_points[j] - final_points[j - 1]
                        if internal_gap < min_gap:
                            min_gap = internal_gap
                            min_idx = j
                    final_points.pop(min_idx)
                return final_points

            # Fewer cut points than needed — subdivide the largest segment
            # to create additional cut points.
            while len(final_points) < target_len:
                max_gap = 0.0
                max_idx = 0
                for j in range(len(final_points) - 1):
                    gap = final_points[j + 1] - final_points[j]
                    if gap > max_gap:
                        max_gap = gap
                        max_idx = j
                mid = round((final_points[max_idx] + final_points[max_idx + 1]) / 2, 3)
                final_points.insert(max_idx + 1, mid)
            return final_points

    shot_dur = seg_duration / shot_count
    return [round(seg_offset + i * shot_dur, 3) for i in range(shot_count + 1)]


def _expand_long_source_windows(shots: list[JsonDict], *, slot_hint_sec: float) -> list[JsonDict]:
    if not shots:
        return []

    expanded: list[JsonDict] = []
    effective_slot = max(0.8, slot_hint_sec)
    for shot in shots:
        source_in = _as_float(shot.get("in_point"))
        source_out = _as_float(shot.get("out_point"))
        source_dur = max(0.0, source_out - source_in)
        if source_dur <= 60.0:
            expanded.append(shot)
            continue

        split_count = min(3, max(2, math.ceil(source_dur / 60.0)))
        usable_span = max(0.0, source_dur - effective_slot)
        step = usable_span / max(1, split_count - 1)
        base_shot_id = str(shot.get("shot_id", "shot"))
        for index in range(split_count):
            sample_in = round(source_in + step * index, 3)
            sample_out = round(min(source_out, sample_in + effective_slot), 3)
            if sample_out <= sample_in:
                sample_out = round(min(source_out, sample_in + 0.001), 3)
            expanded.append(
                {
                    **shot,
                    "shot_id": f"{base_shot_id}_part{index + 1}",
                    "in_point": sample_in,
                    "out_point": sample_out,
                }
            )

    return expanded


def _apply_proxy_looping(
    *,
    source_in: float,
    source_out: float,
    tl_start: float,
    proxy_path: str,
    proxy_duration_sec: float,
    seg_id: str,
    chapter_id: str,
    sentence_aligned: bool = False,
    target_duration_sec: float = 0.0,
    segment_shot_index: int = -1,
) -> list[JsonDict]:
    if proxy_duration_sec <= 0.0:
        return [
            _make_video_clip(
                proxy_path=proxy_path,
                in_point=max(0.0, source_in),
                out_point=max(0.001, source_out),
                tl_start=tl_start,
                seg_id=seg_id,
                chapter_id=chapter_id,
                sentence_aligned=sentence_aligned,
                target_duration_sec=target_duration_sec,
                segment_shot_index=segment_shot_index,
            )
        ]

    effective_in = source_in % proxy_duration_sec
    clip_duration = source_out - source_in
    effective_out = effective_in + clip_duration

    if effective_out <= proxy_duration_sec:
        return [
            _make_video_clip(
                proxy_path=proxy_path,
                in_point=round(effective_in, 3),
                out_point=round(effective_out, 3),
                tl_start=tl_start,
                seg_id=seg_id,
                chapter_id=chapter_id,
                sentence_aligned=sentence_aligned,
                target_duration_sec=target_duration_sec,
                segment_shot_index=segment_shot_index,
            )
        ]

    dur_a = proxy_duration_sec - effective_in
    dur_b = clip_duration - dur_a
    clips: list[JsonDict] = []
    target_a = 0.0
    target_b = 0.0
    if target_duration_sec > 0.0 and clip_duration > 0.0:
        target_a = round(target_duration_sec * (dur_a / clip_duration), 3)
        target_b = round(max(0.0, target_duration_sec - target_a), 3)
    clips.append(
        _make_video_clip(
            proxy_path=proxy_path,
            in_point=round(effective_in, 3),
            out_point=round(proxy_duration_sec, 3),
            tl_start=round(tl_start, 3),
            seg_id=seg_id,
            chapter_id=chapter_id,
            sentence_aligned=sentence_aligned,
            target_duration_sec=target_a,
            segment_shot_index=segment_shot_index,
        )
    )
    clips.append(
        _make_video_clip(
            proxy_path=proxy_path,
            in_point=0.0,
            out_point=round(dur_b, 3),
            tl_start=round(tl_start + dur_a, 3),
            seg_id=seg_id,
            chapter_id=chapter_id,
            sentence_aligned=sentence_aligned,
            target_duration_sec=target_b,
            segment_shot_index=segment_shot_index,
        )
    )
    return clips


def _make_video_clip(
    *,
    proxy_path: str,
    in_point: float,
    out_point: float,
    tl_start: float,
    seg_id: str,
    chapter_id: str,
    sentence_aligned: bool = False,
    target_duration_sec: float = 0.0,
    segment_shot_index: int = -1,
) -> JsonDict:
    duration = out_point - in_point
    clip: JsonDict = {
        "track_id": "video",
        "clip_ref": proxy_path,
        "in_point": in_point,
        "out_point": out_point,
        "timeline_start": tl_start,
        "timeline_end": round(tl_start + duration, 3),
        "transition": {"type": "cut", "duration": 0.0},
        "narration_anchor": seg_id,
        "chapter_id": chapter_id,
        "volume_db": -100.0,
    }
    if sentence_aligned:
        clip["sentence_aligned"] = True
    if target_duration_sec > 0.0:
        clip["target_duration_sec"] = round(target_duration_sec, 3)
    if segment_shot_index >= 0:
        clip["segment_shot_index"] = segment_shot_index
    return clip


def _read_bridge_boundary(shot: JsonDict) -> str:
    match_details = shot.get("match_details")
    if not isinstance(match_details, dict):
        return ""
    match_details_dict = cast(JsonDict, match_details)
    boundary = str(match_details_dict.get("bridge_boundary", "")).strip()
    if not bool(match_details_dict.get("bridge_candidate")):
        return ""
    return boundary


def fill_trailing_narration_gap(
    *,
    video_clips: list[JsonDict],
    narration_clips: list[JsonDict],
    proxy_duration_sec: float,
    logger: logging.Logger,
) -> float:
    """Extend the last video clip when narration extends beyond video end.

    Returns the fill amount in seconds (0.0 if no fill needed).
    Mutates video_clips in-place. — Jimi
    """
    if not video_clips or not narration_clips:
        return 0.0

    video_end = max(_as_float(c.get("timeline_end")) for c in video_clips)
    narration_end = max(_as_float(c.get("out_point")) for c in narration_clips)
    overflow = round(narration_end - video_end, 3)

    if overflow <= 0.5:
        return 0.0

    logger.warning(
        "Narration extends %.3fs beyond video end (video=%.3f, narration=%.3f) — filling",
        overflow,
        video_end,
        narration_end,
    )

    last_clip = max(video_clips, key=lambda c: _as_float(c.get("timeline_end")))
    last_clip["timeline_end"] = round(narration_end, 3)

    prev_out = _as_float(last_clip.get("out_point"))
    last_clip["out_point"] = _wrapped_out_point(prev_out, overflow, proxy_duration_sec)

    logger.info(
        "Extended last video clip by %.3fs to cover trailing narration gap (new timeline_end=%.3f)",
        overflow,
        narration_end,
    )

    return overflow


def enforce_monotonic_source(
    *,
    video_clips: list[JsonDict],
    proxy_duration_sec: float,
    logger: logging.Logger,
) -> int:
    if not video_clips:
        return 0

    video_clips.sort(key=lambda c: _as_float(c.get("timeline_start")))
    fixes = 0
    skipped = 0

    for i in range(1, len(video_clips)):
        prev_out = _as_float(video_clips[i - 1].get("out_point"))
        cur_in = _as_float(video_clips[i].get("in_point"))
        cur_out = _as_float(video_clips[i].get("out_point"))

        if cur_in < prev_out - 0.001:
            same_chapter = str(video_clips[i].get("chapter_id", "")) == str(
                video_clips[i - 1].get("chapter_id", "")
            )

            if not same_chapter:
                skipped += 1
                logger.debug(
                    "Skipped monotonic fix on clip %d (cross-chapter %s->%s): "
                    "source backward jump %.3fs (%.3f->%.3f)",
                    i,
                    str(video_clips[i - 1].get("chapter_id", "")),
                    str(video_clips[i].get("chapter_id", "")),
                    prev_out - cur_in,
                    prev_out,
                    cur_in,
                )
                continue

            cur_aligned = bool(video_clips[i].get("sentence_aligned"))
            prev_aligned = bool(video_clips[i - 1].get("sentence_aligned"))

            if cur_aligned or prev_aligned:
                skipped += 1
                logger.warning(
                    "Skipped monotonic fix on clip %d (sentence_aligned, chapter %s): "
                    "source backward jump %.3fs (%.3f->%.3f) — intentional non-linear cut",
                    i,
                    str(video_clips[i].get("chapter_id", "")),
                    prev_out - cur_in,
                    prev_out,
                    cur_in,
                )
                continue

            overlap = prev_out - cur_in
            new_in = round(prev_out, 3)
            cur_dur = cur_out - cur_in
            new_out = round(new_in + cur_dur, 3)

            if proxy_duration_sec > 0.0 and new_out > proxy_duration_sec:
                new_out = round(proxy_duration_sec, 3)

            if new_out <= new_in:
                new_out = round(new_in + 0.001, 3)

            video_clips[i]["in_point"] = new_in
            video_clips[i]["out_point"] = new_out
            fixes += 1
            logger.debug(
                "Monotonic fix clip %d: in_point %.3f->%.3f (overlap %.3fs)",
                i,
                cur_in,
                new_in,
                overlap,
            )

    if skipped > 0:
        logger.info(
            "Monotonic enforcement: %d fixes applied, %d skipped (sentence_aligned non-linear)",
            fixes,
            skipped,
        )

    return fixes


def clamp_source_to_narrative_end(
    *,
    video_clips: list[JsonDict],
    narrative_end_sec: float,
) -> int:
    if narrative_end_sec <= 0.0:
        return 0

    fixes = 0
    to_remove: list[int] = []
    for i, clip in enumerate(video_clips):
        in_point = _as_float(clip.get("in_point"))
        out_point = _as_float(clip.get("out_point"))
        if out_point <= narrative_end_sec:
            continue
        new_out = round(min(out_point, narrative_end_sec), 3)
        if new_out <= in_point:
            to_remove.append(i)
            fixes += 1
            continue
        clip["out_point"] = new_out
        fixes += 1

    for idx in reversed(to_remove):
        video_clips.pop(idx)

    return fixes


def _as_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0


def _as_dict_of_lists(value: object) -> dict[str, list[JsonDict]]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, list[JsonDict]] = {}
    for key, item in cast(dict[object, object], value).items():
        if not isinstance(key, str) or not isinstance(item, list):
            continue
        item_list = cast(list[object], item)
        result[key] = [cast(JsonDict, shot) for shot in item_list if isinstance(shot, dict)]
    return result


def _as_int(value: object, *, default: int = 0) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


def _wrapped_out_point(current_out: float, delta: float, proxy_duration_sec: float) -> float:
    next_out = current_out + delta
    if proxy_duration_sec > 0.0 and next_out > proxy_duration_sec:
        next_out = math.fmod(next_out, proxy_duration_sec)
    return round(next_out, 3)
