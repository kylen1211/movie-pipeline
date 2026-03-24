from __future__ import annotations

# Author: Jimi

import logging
from typing import cast

JsonDict = dict[str, object]

_VALID_EMOTION_ARCS = frozenset({"tension", "climax", "humor", "sadness", "calm", "awe"})


def map_segments_to_chapters(
    *,
    segments: list[JsonDict],
    beat_sheet: JsonDict | None,
    logger: logging.Logger,
) -> tuple[list[JsonDict], bool]:
    """Map segments to chapters, return (chapter_list, needs_review)."""
    explicit_chapters = _group_by_explicit_chapter_id(segments=segments, beat_sheet=beat_sheet)
    if explicit_chapters is not None:
        return explicit_chapters, False

    if beat_sheet is None:
        return _fallback_single_chapter(segments=segments, logger=logger)

    chapters_raw = beat_sheet.get("chapters")
    if not isinstance(chapters_raw, list) or len(cast(list[object], chapters_raw)) == 0:
        logger.warning("beat_sheet.chapters empty or missing, fallback to single chapter")
        return _fallback_single_chapter(segments=segments, logger=logger)

    chapters_data = cast(list[JsonDict], chapters_raw)
    return _distribute_by_target_words(
        segments=segments,
        chapters_data=chapters_data,
        logger=logger,
    )


def _group_by_explicit_chapter_id(
    *, segments: list[JsonDict], beat_sheet: JsonDict | None
) -> list[JsonDict] | None:
    if not segments:
        return None
    if not all(
        isinstance(seg.get("chapter_id"), str) and str(seg.get("chapter_id", ""))
        for seg in segments
    ):
        return None

    chapter_meta: dict[str, JsonDict] = {}
    if beat_sheet is not None:
        chapters_raw = beat_sheet.get("chapters")
        if isinstance(chapters_raw, list):
            for item in cast(list[JsonDict], chapters_raw):
                cid = str(item.get("chapter_id", ""))
                if cid:
                    chapter_meta[cid] = item

    ordered_ids: list[str] = []
    grouped_segments: dict[str, list[JsonDict]] = {}
    for segment in segments:
        chapter_id = str(segment.get("chapter_id", ""))
        if chapter_id not in grouped_segments:
            grouped_segments[chapter_id] = []
            ordered_ids.append(chapter_id)
        grouped_segments[chapter_id].append(segment)

    chapters: list[JsonDict] = []
    for chapter_id in ordered_ids:
        chapter_segments = grouped_segments[chapter_id]
        meta = chapter_meta.get(chapter_id, {})
        emotion_arc = str(meta.get("emotion_arc", "neutral"))
        if emotion_arc not in _VALID_EMOTION_ARCS:
            emotion_arc = "neutral"
        chapter: JsonDict = {
            "chapter_id": chapter_id,
            "chapter_label": str(
                meta.get("chapter_label", chapter_segments[0].get("chapter_label", chapter_id))
            ),
            "emotion_arc": emotion_arc,
            "segment_ids": [
                str(seg.get("id", "")) for seg in chapter_segments if str(seg.get("id", ""))
            ],
            "segments": chapter_segments,
        }
        sequence_id_range = meta.get(
            "sequence_id_range", chapter_segments[0].get("sequence_id_range")
        )
        if isinstance(sequence_id_range, list) and sequence_id_range:
            chapter["sequence_id_range"] = sequence_id_range
        chapters.append(chapter)
    return chapters


def select_shots_for_chapters(
    *,
    chapters: list[JsonDict],
    scene_index: JsonDict,
    proxy_path: str,
    proxy_duration_sec: float,
    min_shot_duration_sec: float,
    max_shot_duration_sec: float,
    logger: logging.Logger,
) -> None:
    """Mutate chapters in-place, adding 'shots' list to each chapter."""
    seq_map = _build_sequence_map(scene_index)

    for chapter in chapters:
        segs = cast(list[JsonDict], chapter.get("segments", []))
        chapter_duration = sum(_as_float(s.get("duration_sec")) for s in segs)
        if chapter_duration <= 0.0:
            chapter["shots"] = []
            continue

        shots = _collect_shots_from_sequences(
            chapter=chapter,
            seq_map=seq_map,
            logger=logger,
        )

        if len(shots) == 0:
            shots = _generate_proxy_shots(
                chapter=chapter,
                proxy_path=proxy_path,
                proxy_duration_sec=proxy_duration_sec,
                chapter_duration=chapter_duration,
                min_shot_duration_sec=min_shot_duration_sec,
                max_shot_duration_sec=max_shot_duration_sec,
                logger=logger,
            )

        chapter["shots"] = shots


def _fallback_single_chapter(
    *,
    segments: list[JsonDict],
    logger: logging.Logger,
) -> tuple[list[JsonDict], bool]:
    seg_ids = [str(s.get("id", f"seg_{i}")) for i, s in enumerate(segments)]
    chapter: JsonDict = {
        "chapter_id": "ch_001",
        "chapter_label": "Full Commentary",
        "emotion_arc": "neutral",
        "segment_ids": seg_ids,
        "segments": list(segments),
    }
    logger.info("No beat_sheet: single chapter fallback, needs_review=true")
    return [chapter], True


def _distribute_by_target_words(
    *,
    segments: list[JsonDict],
    chapters_data: list[JsonDict],
    logger: logging.Logger,
) -> tuple[list[JsonDict], bool]:
    needs_review = False
    total_words = sum(max(0, _as_int(ch.get("target_words"))) for ch in chapters_data)
    if total_words <= 0:
        total_words = len(chapters_data)

    proportions: list[float] = []
    for ch in chapters_data:
        tw = max(0, _as_int(ch.get("target_words")))
        proportions.append(tw / total_words if total_words > 0 else 1.0 / len(chapters_data))

    n_segments = len(segments)
    allocations: list[int] = []
    allocated = 0
    for i, prop in enumerate(proportions):
        if i == len(proportions) - 1:
            allocations.append(n_segments - allocated)
        else:
            count = max(0, round(prop * n_segments))
            count = min(count, n_segments - allocated)
            allocations.append(count)
            allocated += count

    chapters: list[JsonDict] = []
    seg_cursor = 0
    for i, ch_data in enumerate(chapters_data):
        count = allocations[i]
        ch_segments = segments[seg_cursor : seg_cursor + count]
        seg_cursor += count

        chapter_id = str(ch_data.get("chapter_id", f"ch_{i + 1:03d}"))
        chapter_label = str(ch_data.get("chapter_label", f"Chapter {i + 1}"))
        emotion_arc = str(ch_data.get("emotion_arc", "neutral"))
        if emotion_arc not in _VALID_EMOTION_ARCS:
            emotion_arc = "neutral"

        seg_ids = [
            str(s.get("id", f"seg_{seg_cursor - count + j}")) for j, s in enumerate(ch_segments)
        ]

        chapter: JsonDict = {
            "chapter_id": chapter_id,
            "chapter_label": chapter_label,
            "emotion_arc": emotion_arc,
            "segment_ids": seg_ids,
            "segments": ch_segments,
            "sequence_id_range": ch_data.get("sequence_id_range"),
        }
        chapters.append(chapter)

    if seg_cursor < n_segments:
        logger.warning("Excess segments (%d) appended to last chapter", n_segments - seg_cursor)
        last = chapters[-1]
        extra = segments[seg_cursor:]
        cast(list[JsonDict], last["segments"]).extend(extra)
        extra_ids = [str(s.get("id", f"seg_{seg_cursor + j}")) for j, s in enumerate(extra)]
        cast(list[str], last["segment_ids"]).extend(extra_ids)
        needs_review = True

    return chapters, needs_review


def apply_shot_plan_to_chapters(
    *,
    chapters: list[JsonDict],
    shot_plan: JsonDict,
    narrative_end_sec: float | None = None,
    logger: logging.Logger,
) -> None:
    """Populate chapter['shots'] from shot_plan assignments instead of scene_index.

    Maps shot_plan.assignments (keyed by segment_id) to chapters via
    chapter.segment_ids. Shots are de-duplicated by shot_id within each chapter
    and sorted by in_point. Chapters with no matching assignments get an empty list.
    """
    assignments = shot_plan.get("assignments")
    if not isinstance(assignments, list):
        logger.warning("shot_plan has no assignments list, chapters get empty shots")
        for ch in chapters:
            ch["shots"] = []
        return

    seg_to_shots: dict[str, list[JsonDict]] = {}
    for assignment in cast(list[JsonDict], assignments):
        seg_id = str(assignment.get("segment_id", ""))
        raw_shots = assignment.get("shots")
        if not isinstance(raw_shots, list) or not seg_id:
            continue
        is_sentence_aligned = bool(assignment.get("sentence_aligned"))
        for shot_index, s in enumerate(cast(list[JsonDict], raw_shots)):
            match_details = s.get("match_details")
            normalised: JsonDict = {
                "shot_id": str(s.get("shot_id", "")),
                "in_point": round(_as_float(s.get("in_point")), 3),
                "out_point": round(_as_float(s.get("out_point")), 3),
                "target_duration_sec": round(_as_float(s.get("target_duration_sec")), 3),
                "confidence": round(_as_float(s.get("confidence")), 3),
                "source": "shot_plan",
                "route": str(s.get("route", "")),
                "segment_shot_index": shot_index,
                "match_details": cast(JsonDict, match_details)
                if isinstance(match_details, dict)
                else {},
            }
            if is_sentence_aligned:
                normalised["sentence_aligned"] = True
            seg_to_shots.setdefault(seg_id, []).append(normalised)

    for chapter in chapters:
        seg_ids = cast(list[str], chapter.get("segment_ids", []))
        seen_shot_ids: set[str] = set()
        chapter_shots: list[JsonDict] = []
        segment_shots_map: dict[str, list[JsonDict]] = {}
        for sid in seg_ids:
            segment_shots = list(seg_to_shots.get(sid, []))
            segment_shots.sort(key=lambda s: _as_float(s.get("in_point")))
            if segment_shots:
                segment_shots_map[sid] = segment_shots
            for shot in segment_shots:
                shot_id = str(shot.get("shot_id", ""))
                if shot_id and shot_id in seen_shot_ids:
                    continue
                if shot_id:
                    seen_shot_ids.add(shot_id)
                chapter_shots.append(shot)

        chapter_shots.sort(key=lambda s: _as_float(s.get("in_point")))
        if narrative_end_sec is not None:
            chapter_shots = _trim_shots_to_narrative_end(
                shots=chapter_shots,
                narrative_end_sec=narrative_end_sec,
            )
            segment_shots_map = {
                seg_id: _trim_shots_to_narrative_end(
                    shots=list(segment_shots),
                    narrative_end_sec=narrative_end_sec,
                )
                for seg_id, segment_shots in segment_shots_map.items()
            }
        chapter["shots"] = chapter_shots
        if segment_shots_map:
            chapter["segment_shots_map"] = segment_shots_map
        logger.info(
            "Chapter %s: %d shots from shot_plan (segments: %s)",
            chapter.get("chapter_id"),
            len(chapter_shots),
            ", ".join(seg_ids[:3]) + ("..." if len(seg_ids) > 3 else ""),
        )


def _trim_shots_to_narrative_end(
    *, shots: list[JsonDict], narrative_end_sec: float
) -> list[JsonDict]:
    trimmed: list[JsonDict] = []
    for shot in shots:
        in_point = _as_float(shot.get("in_point"))
        out_point = _as_float(shot.get("out_point"))
        if in_point >= narrative_end_sec or out_point <= in_point:
            continue
        if out_point > narrative_end_sec:
            updated = dict(shot)
            updated["out_point"] = round(narrative_end_sec, 3)
            trimmed.append(updated)
            continue
        trimmed.append(shot)

    if trimmed:
        last_shot = trimmed[-1]
        trimmed = trimmed[:-1] + _split_terminal_shot(last_shot)

    return trimmed


def _split_terminal_shot(shot: JsonDict) -> list[JsonDict]:
    return [shot]


def _build_sequence_map(scene_index: JsonDict) -> dict[str, JsonDict]:
    sequences = scene_index.get("sequences")
    if not isinstance(sequences, list):
        return {}
    result: dict[str, JsonDict] = {}
    for seq in cast(list[JsonDict], sequences):
        seq_id = str(seq.get("id", ""))
        if seq_id:
            result[seq_id] = seq
    return result


def _collect_shots_from_sequences(
    *,
    chapter: JsonDict,
    seq_map: dict[str, JsonDict],
    logger: logging.Logger,
) -> list[JsonDict]:
    seq_range = chapter.get("sequence_id_range")
    if not isinstance(seq_range, list) or len(cast(list[object], seq_range)) == 0:
        return []

    shots: list[JsonDict] = []
    for seq_id in cast(list[object], seq_range):
        sid = str(seq_id)
        seq = seq_map.get(sid)
        if seq is None:
            logger.warning("sequence_id_range ref %s not found in scene_index", sid)
            continue
        seq_shots = seq.get("shots")
        if isinstance(seq_shots, list):
            for shot in cast(list[JsonDict], seq_shots):
                shots.append(
                    {
                        "shot_id": str(shot.get("id", "")),
                        "in_point": round(
                            _as_float(shot.get("timecode_in", shot.get("start_sec"))), 3
                        ),
                        "out_point": round(
                            _as_float(shot.get("timecode_out", shot.get("end_sec"))), 3
                        ),
                        "source": "scene_index",
                    }
                )
        elif seq.get("start_sec") is not None and seq.get("end_sec") is not None:
            shots.append(
                {
                    "shot_id": f"vshot_{sid}",
                    "in_point": round(_as_float(seq.get("start_sec")), 3),
                    "out_point": round(_as_float(seq.get("end_sec")), 3),
                    "source": "scene_index",
                }
            )

    shots.sort(key=lambda s: _as_float(s.get("in_point")))
    return shots


def _generate_proxy_shots(
    *,
    chapter: JsonDict,
    proxy_path: str,
    proxy_duration_sec: float,
    chapter_duration: float,
    min_shot_duration_sec: float,
    max_shot_duration_sec: float,
    logger: logging.Logger,
) -> list[JsonDict]:
    _ = proxy_path
    _ = proxy_duration_sec
    target_count = max(1, round(chapter_duration / 5.0))
    avg_dur = chapter_duration / target_count
    avg_dur = max(min_shot_duration_sec, min(avg_dur, max_shot_duration_sec))
    target_count = max(1, round(chapter_duration / avg_dur))

    segs = cast(list[JsonDict], chapter.get("segments", []))
    chapter_start = _as_float(segs[0].get("offset_sec")) if segs else 0.0

    shots: list[JsonDict] = []
    for i in range(target_count):
        in_pt = round(chapter_start + i * avg_dur, 3)
        out_pt = round(chapter_start + (i + 1) * avg_dur, 3)
        if i == target_count - 1:
            out_pt = round(chapter_start + chapter_duration, 3)
        shots.append(
            {
                "shot_id": f"proxy_{i:04d}",
                "in_point": in_pt,
                "out_point": out_pt,
                "source": "proxy_continuous",
            }
        )

    logger.info(
        "Chapter %s: generated %d proxy shots (avg %.1fs)",
        chapter.get("chapter_id"),
        len(shots),
        avg_dur,
    )
    return shots


def _as_float(value: object) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0


def _as_int(value: object) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0
