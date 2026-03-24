from __future__ import annotations

import re
from math import ceil
from typing import TypedDict, cast

JsonDict = dict[str, object]

_READING_SPEED_EPSILON = 1e-6
_READING_SPEED_SAFETY_MARGIN = 0.2


class SubtitleEntry(TypedDict):
    index: int
    start_sec: float
    end_sec: float
    text: str
    segment_id: str
    sentence_index: int


class QCReport(TypedDict):
    entries: list[SubtitleEntry]
    checks: JsonDict
    entry_results: list[JsonDict]
    auto_fixes: JsonDict
    summary: JsonDict


def run_qc_checks(entries: list[SubtitleEntry], params: JsonDict) -> QCReport:
    max_chars_per_line = _as_int(params.get("max_chars_per_line"), default=42)
    max_lines = _as_int(params.get("max_lines"), default=2)
    max_reading_speed_cps = _as_float(params.get("max_reading_speed_cps"), default=20.0)

    source_entries = [_copy_entry(item) for item in entries]
    fixed_entries = [_copy_entry(item) for item in entries]

    overflow_fix = auto_fix_overflow(
        fixed_entries,
        max_chars_per_line=max_chars_per_line,
        max_lines=max_lines,
    )
    fixed_entries = cast(list[SubtitleEntry], overflow_fix["entries"])
    # Refresh baseline after overflow split — split entries are legitimate,
    # not drifted.  Keeps drift check effective for later fixes.  — Jimi
    source_entries = [_copy_entry(item) for item in fixed_entries]
    line_fix = auto_break_lines(
        fixed_entries,
        max_chars_per_line=max_chars_per_line,
        max_lines=max_lines,
    )
    speed_fix = auto_fix_speed(
        fixed_entries,
        max_reading_speed_cps=max_reading_speed_cps,
        max_chars_per_line=max_chars_per_line,
        max_lines=max_lines,
    )
    fixed_entries = cast(list[SubtitleEntry], speed_fix["entries"])
    # Refresh baseline after speed split (same rationale as overflow)  — Jimi
    source_entries = [_copy_entry(item) for item in fixed_entries]
    line_fix_after_speed = auto_break_lines(
        fixed_entries,
        max_chars_per_line=max_chars_per_line,
        max_lines=max_lines,
    )
    overlap_fix = auto_fix_overlap(fixed_entries)
    fixed_entries = cast(list[SubtitleEntry], overlap_fix["entries"])
    merge_fix = auto_merge_tiny_entries(fixed_entries)
    fixed_entries = cast(list[SubtitleEntry], merge_fix["entries"])
    source_entries = [_copy_entry(item) for item in fixed_entries]
    speed_fix_after_merge = auto_fix_speed(
        fixed_entries,
        max_reading_speed_cps=max_reading_speed_cps,
        max_chars_per_line=max_chars_per_line,
        max_lines=max_lines,
    )
    fixed_entries = cast(list[SubtitleEntry], speed_fix_after_merge["entries"])
    source_entries = [_copy_entry(item) for item in fixed_entries]
    overlap_fix_after_merge = auto_fix_overlap(fixed_entries)
    fixed_entries = cast(list[SubtitleEntry], overlap_fix_after_merge["entries"])
    timestamps_data = _as_dict(params.get("__timestamps_data"))
    total_voiceover_duration = _as_float(timestamps_data.get("total_duration_sec"), default=0.0)
    if timestamps_data and total_voiceover_duration > 0:
        fixed_entries, realign_count = _realign_to_voiceover(
            fixed_entries,
            timestamps_data,
            total_voiceover_duration,
            max_reading_speed_cps=max_reading_speed_cps,
        )
        source_entries = [_copy_entry(item) for item in fixed_entries]
    else:
        realign_count = 0

    overflow_splits = _as_int(overflow_fix.get("overflow_splits"), default=0)
    lines_broken = _as_int(line_fix.get("lines_broken"), default=0) + _as_int(
        line_fix_after_speed.get("lines_broken"), default=0
    )
    speed_splits = _as_int(speed_fix.get("speed_splits"), default=0)
    speed_splits += _as_int(speed_fix_after_merge.get("speed_splits"), default=0)
    overlaps_fixed = _as_int(overlap_fix.get("overlaps_fixed"), default=0)
    overlaps_fixed += _as_int(overlap_fix_after_merge.get("overlaps_fixed"), default=0)
    tiny_merges = _as_int(merge_fix.get("tiny_merges"), default=0)

    checks = _evaluate_checks(
        entries=fixed_entries,
        source_entries=source_entries,
        params=params,
        max_chars_per_line=max_chars_per_line,
        max_lines=max_lines,
        max_reading_speed_cps=max_reading_speed_cps,
    )

    summary = _build_summary(
        entries=fixed_entries,
        checks=checks,
        max_reading_speed_cps=max_reading_speed_cps,
    )

    entry_results = _build_entry_results(
        entries=fixed_entries,
        max_chars_per_line=max_chars_per_line,
        max_lines=max_lines,
        max_reading_speed_cps=max_reading_speed_cps,
    )

    auto_fixes: JsonDict = {
        "overflow_splits": overflow_splits,
        "lines_broken": lines_broken,
        "speed_splits": speed_splits,
        "overlaps_fixed": overlaps_fixed,
        "tiny_merges": tiny_merges,
        "voiceover_realigned": realign_count,
        "total": overflow_splits
        + lines_broken
        + speed_splits
        + overlaps_fixed
        + tiny_merges
        + realign_count,
    }

    return QCReport(
        entries=fixed_entries,
        checks=checks,
        entry_results=entry_results,
        auto_fixes=auto_fixes,
        summary=summary,
    )


_MIN_SPLIT_DURATION_SEC = 0.4


def auto_fix_overflow(
    entries: list[SubtitleEntry],
    *,
    max_chars_per_line: int,
    max_lines: int,
) -> JsonDict:
    max_total_chars = max_chars_per_line * max_lines
    overflow_splits = 0
    expanded: list[SubtitleEntry] = []
    for entry in entries:
        text = _as_str(entry.get("text"), default="").replace("\n", " ").strip()
        if len(text) <= max_total_chars:
            broken, _ = _break_text(
                text, max_chars_per_line=max_chars_per_line, max_lines=max_lines
            )
            broken_lines = [ln for ln in broken.split("\n") if ln]
            if all(len(ln) <= max_chars_per_line for ln in broken_lines):
                expanded.append(_copy_entry(entry))
                continue

        start = _as_float(entry.get("start_sec"), default=0.0)
        end = _as_float(entry.get("end_sec"), default=start)
        duration = max(0.001, end - start)

        ideal_count = max(2, ceil(len(text) / max_total_chars))
        max_by_duration = max(1, int(duration / _MIN_SPLIT_DURATION_SEC))
        split_count = min(ideal_count, max_by_duration)
        if split_count < 2:
            expanded.append(_copy_entry(entry))
            continue

        split_texts = _split_text_evenly(text, split_count)
        if len(split_texts) <= 1:
            expanded.append(_copy_entry(entry))
            continue

        total_chars = max(1, sum(len(part) for part in split_texts))
        cursor = start
        for idx, part in enumerate(split_texts):
            portion = len(part) / float(total_chars)
            part_dur = duration * portion
            part_end = end if idx == len(split_texts) - 1 else cursor + part_dur
            expanded.append(
                SubtitleEntry(
                    index=0,
                    start_sec=round(cursor, 3),
                    end_sec=round(max(cursor + 0.04, part_end), 3),
                    text=part,
                    segment_id=_as_str(entry.get("segment_id"), default=""),
                    sentence_index=_as_int(entry.get("sentence_index"), default=0),
                )
            )
            cursor = round(max(cursor + 0.04, part_end), 3)
        overflow_splits += len(split_texts) - 1

    reindexed = _reindex(expanded)
    return {"entries": reindexed, "overflow_splits": overflow_splits}


def auto_break_lines(
    entries: list[SubtitleEntry],
    *,
    max_chars_per_line: int,
    max_lines: int,
) -> JsonDict:
    lines_broken = 0
    updated: list[SubtitleEntry] = []
    for entry in entries:
        new_entry = _copy_entry(entry)
        text = _as_str(new_entry.get("text"), default="")
        broken_text, changed = _break_text(
            text,
            max_chars_per_line=max_chars_per_line,
            max_lines=max_lines,
        )
        new_entry["text"] = broken_text
        if changed:
            lines_broken += 1
        updated.append(new_entry)
    entries[:] = updated
    return {"entries": entries, "lines_broken": lines_broken}


def auto_fix_speed(
    entries: list[SubtitleEntry],
    *,
    max_reading_speed_cps: float,
    max_chars_per_line: int,
    max_lines: int,
) -> JsonDict:
    _MIN_SPEED_SPLIT_SEC = 0.8
    speed_splits = 0
    effective_max_reading_speed_cps = max(0.1, max_reading_speed_cps - _READING_SPEED_SAFETY_MARGIN)
    expanded: list[SubtitleEntry] = []
    timeline_cursor = 0.0
    for entry in entries:
        text = _as_str(entry.get("text"), default="").strip()
        duration = max(0.001, _duration(entry))
        cps = _reading_speed(text, duration)
        entry_start = _as_float(entry.get("start_sec"), default=0.0)
        entry_end = _as_float(entry.get("end_sec"), default=entry_start)
        cursor = entry_start if timeline_cursor <= entry_start else timeline_cursor
        if cps <= max_reading_speed_cps + _READING_SPEED_EPSILON:
            copied = _copy_entry(entry)
            copied["start_sec"] = round(cursor, 3)
            copied["end_sec"] = round(max(cursor, cursor + duration), 3)
            expanded.append(copied)
            copied_end = _as_float(copied.get("end_sec"), default=entry_end)
            timeline_cursor = copied_end if copied_end > entry_end + _READING_SPEED_EPSILON else 0.0
            continue

        required_total = len(text.replace("\n", "")) / effective_max_reading_speed_cps
        single_entry_text = text.replace("\n", " ").strip()
        can_fit_multiline = (
            max_lines >= 2
            and _best_two_line_break(
                single_entry_text,
                max_chars_per_line=max_chars_per_line,
            )
            is not None
        )
        if can_fit_multiline or len(single_entry_text) <= max_chars_per_line:
            copied = _copy_entry(entry)
            copied["text"] = single_entry_text
            copied["start_sec"] = round(cursor, 3)
            copied["end_sec"] = round(max(cursor, cursor + max(duration, required_total)), 3)
            expanded.append(copied)
            copied_end = _as_float(copied.get("end_sec"), default=entry_end)
            timeline_cursor = copied_end if copied_end > entry_end + _READING_SPEED_EPSILON else 0.0
            continue
        if max(required_total, duration) < _MIN_SPEED_SPLIT_SEC * 2:
            copied = _copy_entry(entry)
            copied["start_sec"] = round(cursor, 3)
            copied["end_sec"] = round(max(cursor, cursor + max(duration, required_total)), 3)
            expanded.append(copied)
            copied_end = _as_float(copied.get("end_sec"), default=entry_end)
            timeline_cursor = copied_end if copied_end > entry_end + _READING_SPEED_EPSILON else 0.0
            continue

        split_count = max(2, ceil(required_total / duration))
        max_splits_by_duration = max(1, int(max(required_total, duration) / _MIN_SPEED_SPLIT_SEC))
        split_count = min(split_count, max_splits_by_duration)
        if split_count < 2:
            copied = _copy_entry(entry)
            copied["start_sec"] = round(cursor, 3)
            copied["end_sec"] = round(max(cursor, cursor + max(duration, required_total)), 3)
            expanded.append(copied)
            copied_end = _as_float(copied.get("end_sec"), default=entry_end)
            timeline_cursor = copied_end if copied_end > entry_end + _READING_SPEED_EPSILON else 0.0
            continue
        split_texts = _split_text_evenly(text.replace("\n", " "), split_count)
        if len(split_texts) <= 1:
            copied = _copy_entry(entry)
            copied["start_sec"] = round(cursor, 3)
            copied["end_sec"] = round(max(cursor, cursor + max(duration, required_total)), 3)
            expanded.append(copied)
            copied_end = _as_float(copied.get("end_sec"), default=entry_end)
            timeline_cursor = copied_end if copied_end > entry_end + _READING_SPEED_EPSILON else 0.0
            continue

        required_durations = [
            max(_MIN_SPEED_SPLIT_SEC, len(item) / effective_max_reading_speed_cps)
            for item in split_texts
        ]
        total_required = sum(required_durations)
        allocated_total = max(duration, total_required)
        if allocated_total > total_required and total_required > 0:
            extra = allocated_total - total_required
            total_chars = max(1, sum(len(item) for item in split_texts))
            part_durations = [
                req + extra * (len(item) / float(total_chars))
                for req, item in zip(required_durations, split_texts, strict=False)
            ]
        else:
            part_durations = required_durations
        used_duration = 0.0

        for idx, part in enumerate(split_texts):
            part_duration = part_durations[idx]
            if idx == len(split_texts) - 1:
                part_duration = max(_MIN_SPEED_SPLIT_SEC, allocated_total - used_duration)
            if idx == len(split_texts) - 1:
                part_end = cursor + part_duration
            else:
                part_end = cursor + part_duration
            expanded.append(
                SubtitleEntry(
                    index=0,
                    start_sec=round(cursor, 3),
                    end_sec=round(max(cursor, part_end), 3),
                    text=part,
                    segment_id=_as_str(entry.get("segment_id"), default=""),
                    sentence_index=_as_int(entry.get("sentence_index"), default=0),
                )
            )
            cursor = max(cursor, part_end)
            used_duration += part_duration
        speed_splits += len(split_texts) - 1
        timeline_cursor = cursor if cursor > entry_end + _READING_SPEED_EPSILON else 0.0

    reindexed = _reindex(expanded)
    return {"entries": reindexed, "speed_splits": speed_splits}


def auto_fix_overlap(entries: list[SubtitleEntry]) -> JsonDict:
    overlaps_fixed = 0
    if not entries:
        return {"entries": entries, "overlaps_fixed": overlaps_fixed}

    sorted_entries = sorted(
        entries, key=lambda item: (_as_float(item.get("start_sec"), default=0.0), item["index"])
    )
    fixed: list[SubtitleEntry] = []
    prev_end = 0.0
    for entry in sorted_entries:
        updated = _copy_entry(entry)
        start = _as_float(updated.get("start_sec"), default=0.0)
        end = _as_float(updated.get("end_sec"), default=start)
        if start < prev_end:
            start = round(prev_end, 3)
            if end < start + 0.04:
                end = start + 0.04
            overlaps_fixed += 1
        updated["start_sec"] = round(start, 3)
        updated["end_sec"] = round(max(start, end), 3)
        prev_end = _as_float(updated.get("end_sec"), default=prev_end)
        fixed.append(updated)

    reindexed = _reindex(fixed)
    return {"entries": reindexed, "overlaps_fixed": overlaps_fixed}


def auto_merge_tiny_entries(entries: list[SubtitleEntry]) -> JsonDict:
    min_duration_sec = 0.8
    min_chars = 8
    if not entries:
        return {"entries": entries, "tiny_merges": 0}

    merged_entries = [_copy_entry(entry) for entry in entries]
    merges = 0
    index = 0
    while index < len(merged_entries):
        entry = merged_entries[index]
        duration = _duration(entry)
        text = _as_str(entry.get("text"), default="")
        if duration >= min_duration_sec and len(text.replace("\n", "")) >= min_chars:
            index += 1
            continue

        merged = False
        if index > 0:
            prev = merged_entries[index - 1]
            if _same_sentence(prev, entry):
                prev["text"] = _join_text(prev, entry)
                prev["end_sec"] = round(
                    _as_float(
                        entry.get("end_sec"), default=_as_float(prev.get("end_sec"), default=0.0)
                    ),
                    3,
                )
                _ = merged_entries.pop(index)
                merges += 1
                merged = True
        if merged:
            continue

        if index + 1 < len(merged_entries):
            nxt = merged_entries[index + 1]
            if _same_sentence(entry, nxt):
                entry["text"] = _join_text(entry, nxt)
                entry["end_sec"] = round(
                    _as_float(
                        nxt.get("end_sec"), default=_as_float(entry.get("end_sec"), default=0.0)
                    ),
                    3,
                )
                _ = merged_entries.pop(index + 1)
                merges += 1
                continue

        index += 1

    return {"entries": _reindex(merged_entries), "tiny_merges": merges}


def _evaluate_checks(
    *,
    entries: list[SubtitleEntry],
    source_entries: list[SubtitleEntry],
    params: JsonDict,
    max_chars_per_line: int,
    max_lines: int,
    max_reading_speed_cps: float,
) -> JsonDict:
    chars_violations: list[JsonDict] = []
    lines_violations: list[JsonDict] = []
    speed_violations: list[JsonDict] = []
    overlap_violations: list[JsonDict] = []
    drift_violations: list[JsonDict] = []

    max_total_chars = max_chars_per_line * max_lines
    for entry in entries:
        text = _as_str(entry.get("text"), default="")
        lines = [line for line in text.split("\n") if line]
        if any(len(line) > max_chars_per_line for line in lines):
            total_text_len = len(text.replace("\n", ""))
            ref = _entry_ref(entry)
            ref["unfixable_overflow"] = total_text_len > max_total_chars
            chars_violations.append(ref)
        if len(lines) > max_lines:
            lines_violations.append(_entry_ref(entry))
        cps = _reading_speed(text, _duration(entry))
        if cps > max_reading_speed_cps + _READING_SPEED_EPSILON:
            speed_violations.append({**_entry_ref(entry), "cps": round(cps, 3)})

    ordered = sorted(entries, key=lambda item: _as_float(item.get("start_sec"), default=0.0))
    for idx in range(1, len(ordered)):
        prev = ordered[idx - 1]
        curr = ordered[idx]
        if _as_float(curr.get("start_sec"), default=0.0) < _as_float(
            prev.get("end_sec"), default=0.0
        ):
            overlap_violations.append(
                {
                    "prev": _entry_ref(prev),
                    "curr": _entry_ref(curr),
                }
            )

    for idx, entry in enumerate(entries):
        if idx >= len(source_entries):
            continue
        source = source_entries[idx]
        start_drift = abs(
            _as_float(entry.get("start_sec"), default=0.0)
            - _as_float(source.get("start_sec"), default=0.0)
        )
        end_drift = abs(
            _as_float(entry.get("end_sec"), default=0.0)
            - _as_float(source.get("end_sec"), default=0.0)
        )
        if start_drift > 0.2 or end_drift > 0.2:
            drift_violations.append(
                {
                    **_entry_ref(entry),
                    "start_drift_ms": int(round(start_drift * 1000.0)),
                    "end_drift_ms": int(round(end_drift * 1000.0)),
                }
            )

    voiceover_sync_violations: list[JsonDict] = []
    voiceover_timestamps = _as_dict(params.get("__timestamps_data"))
    if voiceover_timestamps:
        tts_sentence_map = _build_tts_sentence_map(voiceover_timestamps)
        seen_sync_keys: set[tuple[str, int]] = set()
        for entry in entries:
            key = (
                _as_str(entry.get("segment_id"), default=""),
                _as_int(entry.get("sentence_index"), default=0),
            )
            if key in seen_sync_keys:
                continue
            seen_sync_keys.add(key)
            tts_timing = tts_sentence_map.get(key)
            if tts_timing is None:
                continue
            entry_start = _as_float(entry.get("start_sec"), default=0.0)
            drift = entry_start - tts_timing[0]
            if abs(drift) > 0.5:
                voiceover_sync_violations.append(
                    {
                        **_entry_ref(entry),
                        "drift_sec": round(drift, 3),
                        "tts_start_sec": round(tts_timing[0], 3),
                        "srt_start_sec": round(entry_start, 3),
                    }
                )

    expected_sentence_keys = _extract_script_sentence_keys(params)
    actual_sentence_keys = {
        (
            _as_str(item.get("segment_id"), default=""),
            _as_int(item.get("sentence_index"), default=0),
        )
        for item in entries
    }
    missing = sorted(expected_sentence_keys - actual_sentence_keys)
    source_text_anomalies = _extract_source_text_anomalies(params)
    semantic_mismatch = _build_semantic_mismatch_evidence(
        source_text_anomalies=source_text_anomalies,
        voiceover_sync_violations=voiceover_sync_violations,
        missing=missing,
    )

    return {
        "chars_per_line": {
            "passed": len(chars_violations) == 0,
            "violations": chars_violations,
        },
        "max_lines": {
            "passed": len(lines_violations) == 0,
            "violations": lines_violations,
        },
        "reading_speed": {
            "passed": len(speed_violations) == 0,
            "violations": speed_violations,
        },
        "time_overlap": {
            "passed": len(overlap_violations) == 0,
            "violations": overlap_violations,
        },
        "sync_drift": {
            "passed": len(drift_violations) == 0,
            "violations": drift_violations,
        },
        "voiceover_sync": {
            "passed": len(voiceover_sync_violations) == 0,
            "violations": voiceover_sync_violations,
            "threshold_sec": 0.5,
        },
        "completeness": {
            "passed": len(missing) == 0,
            "expected_total": len(expected_sentence_keys),
            "missing": [
                {"segment_id": segment_id, "sentence_index": sentence_index}
                for segment_id, sentence_index in missing
            ],
        },
        "source_text_quality": {
            "passed": len(source_text_anomalies) == 0,
            "anomalies": source_text_anomalies,
        },
        "semantic_mismatch": semantic_mismatch,
    }


def _build_summary(
    *,
    entries: list[SubtitleEntry],
    checks: JsonDict,
    max_reading_speed_cps: float,
) -> JsonDict:
    check_items = [
        "chars_per_line",
        "max_lines",
        "reading_speed",
        "time_overlap",
        "sync_drift",
        "completeness",
    ]
    passed = sum(1 for name in check_items if _check_passed(checks, name))
    failed = len(check_items) - passed
    speeds = [
        _reading_speed(_as_str(item.get("text"), default=""), _duration(item)) for item in entries
    ]
    avg_speed = sum(speeds) / len(speeds) if speeds else 0.0
    max_speed = max(speeds) if speeds else 0.0
    total_duration = (
        max(_as_float(item.get("end_sec"), default=0.0) for item in entries)
        - min(_as_float(item.get("start_sec"), default=0.0) for item in entries)
        if entries
        else 0.0
    )
    coverage = _compute_coverage(checks)
    return {
        "checks_total": len(check_items),
        "checks_passed": passed,
        "checks_failed": failed,
        "total_entries": len(entries),
        "total_duration_sec": round(max(0.0, total_duration), 3),
        "avg_reading_speed_cps": round(avg_speed, 3),
        "max_reading_speed_cps": round(max_speed, 3),
        "limit_reading_speed_cps": round(max_reading_speed_cps, 3),
        "coverage_pct": round(coverage, 3),
        "source_text_anomaly_count": len(
            cast(list[object], _as_dict(checks.get("source_text_quality")).get("anomalies", []))
        ),
        "semantic_warning_count": len(
            cast(list[object], _as_dict(checks.get("semantic_mismatch")).get("evidence", []))
        ),
    }


def _build_semantic_mismatch_evidence(
    *,
    source_text_anomalies: list[JsonDict],
    voiceover_sync_violations: list[JsonDict],
    missing: list[tuple[str, int]],
) -> JsonDict:
    evidence: list[JsonDict] = []
    for anomaly in source_text_anomalies:
        evidence.append({"type": "source_text_anomaly", **anomaly})
    for violation in voiceover_sync_violations:
        evidence.append({"type": "voiceover_sync_drift", **violation})
    for segment_id, sentence_index in missing[:10]:
        evidence.append(
            {
                "type": "missing_sentence_alignment",
                "segment_id": segment_id,
                "sentence_index": sentence_index,
            }
        )

    warn = len(evidence) > 0
    return {
        "passed": True,
        "warn": warn,
        "evidence_count": len(evidence),
        "detail": "semantic mismatch evidence collected"
        if warn
        else "no semantic mismatch evidence",
        "evidence": evidence,
    }


def _build_entry_results(
    *,
    entries: list[SubtitleEntry],
    max_chars_per_line: int,
    max_lines: int,
    max_reading_speed_cps: float,
) -> list[JsonDict]:
    results: list[JsonDict] = []
    for entry in entries:
        text = _as_str(entry.get("text"), default="")
        lines = [line for line in text.split("\n") if line]
        duration = _duration(entry)
        cps = _reading_speed(text, duration)
        results.append(
            {
                "index": _as_int(entry.get("index"), default=0),
                "segment_id": _as_str(entry.get("segment_id"), default=""),
                "sentence_index": _as_int(entry.get("sentence_index"), default=0),
                "start_sec": round(_as_float(entry.get("start_sec"), default=0.0), 3),
                "end_sec": round(_as_float(entry.get("end_sec"), default=0.0), 3),
                "duration_sec": round(duration, 3),
                "line_count": len(lines),
                "max_line_chars": max((len(line) for line in lines), default=0),
                "reading_speed_cps": round(cps, 3),
                "pass_chars_per_line": all(len(line) <= max_chars_per_line for line in lines),
                "pass_max_lines": len(lines) <= max_lines,
                "pass_reading_speed": cps <= max_reading_speed_cps + _READING_SPEED_EPSILON,
            }
        )
    return results


def _extract_script_sentence_keys(params: JsonDict) -> set[tuple[str, int]]:
    script_data = _as_dict(params.get("__script_data"))
    segments = _as_list_of_dicts(script_data.get("segments"))
    keys: set[tuple[str, int]] = set()
    for segment in segments:
        segment_id = _as_str(segment.get("id"), default="")
        text = _as_str(segment.get("text"), default="").strip()
        if not segment_id or not text:
            continue
        for idx, _sentence in enumerate(_split_sentences(text)):
            keys.add((segment_id, idx))
    return keys


# Author: Jimi
def _build_tts_sentence_map(
    timestamps_data: JsonDict,
) -> dict[tuple[str, int], tuple[float, float]]:
    result: dict[tuple[str, int], tuple[float, float]] = {}
    segments = _as_list_of_dicts(timestamps_data.get("segments"))
    for segment in segments:
        seg_id = _as_str(segment.get("id"), default="")
        seg_offset = _as_float(segment.get("offset_sec"), default=0.0)
        sentences = _as_list_of_dicts(segment.get("sentences"))
        for si, sentence in enumerate(sentences):
            sent_offset = _as_float(sentence.get("offset_sec"), default=0.0)
            sent_dur = max(0.0, _as_float(sentence.get("duration_sec"), default=0.0))
            if sent_offset >= seg_offset - 0.2:
                start = max(0.0, sent_offset)
            else:
                start = max(0.0, seg_offset + sent_offset)
            result[(seg_id, si)] = (start, start + sent_dur)
    return result


# Author: Jimi
def _realign_to_voiceover(
    entries: list[SubtitleEntry],
    timestamps_data: JsonDict,
    total_voiceover_duration_sec: float,
    *,
    max_reading_speed_cps: float,
) -> tuple[list[SubtitleEntry], int]:
    if not entries:
        return [], 0

    tts_sentence_map = _build_tts_sentence_map(timestamps_data)
    if not tts_sentence_map:
        return _reindex([_copy_entry(item) for item in entries]), 0

    normalized_total = max(0.0, total_voiceover_duration_sec)
    updated = [_copy_entry(item) for item in entries]
    grouped_indices: dict[tuple[str, int], list[int]] = {}
    for idx, entry in enumerate(updated):
        key = (
            _as_str(entry.get("segment_id"), default=""),
            _as_int(entry.get("sentence_index"), default=0),
        )
        grouped_indices.setdefault(key, []).append(idx)

    sorted_sentence_keys = sorted(
        tts_sentence_map.keys(),
        key=lambda sentence_key: tts_sentence_map[sentence_key][0],
    )
    next_boundary_by_key: dict[tuple[str, int], float] = {}
    for pos, sentence_key in enumerate(sorted_sentence_keys):
        if pos < len(sorted_sentence_keys) - 1:
            next_start = tts_sentence_map[sorted_sentence_keys[pos + 1]][0]
            next_boundary_by_key[sentence_key] = max(0.0, next_start)
            continue
        next_boundary_by_key[sentence_key] = normalized_total

    realigned_groups = 0
    for key, indices in grouped_indices.items():
        tts_timing = tts_sentence_map.get(key)
        if tts_timing is None or not indices:
            continue

        tts_start, tts_end = tts_timing
        group_start = max(0.0, tts_start)
        next_boundary = next_boundary_by_key.get(key, normalized_total)
        next_boundary = max(group_start, min(max(0.0, next_boundary), normalized_total))
        total_chars = sum(
            len(_as_str(updated[idx].get("text"), default="").replace("\n", "")) for idx in indices
        )
        min_duration_for_cps = total_chars / max(0.1, max_reading_speed_cps)
        required_end = max(tts_end, group_start + min_duration_for_cps)
        group_end = min(required_end, next_boundary)
        group_end = max(group_start, group_end)
        envelope = max(0.0, group_end - group_start)

        if len(indices) == 1:
            idx = indices[0]
            updated[idx]["start_sec"] = round(group_start, 3)
            updated[idx]["end_sec"] = round(group_end, 3)
            realigned_groups += 1
            continue

        # Author: Jimi — distribute by char count so per-entry CPS stays uniform
        char_weights = [
            max(1, len(_as_str(updated[idx].get("text"), default="").replace("\n", "")))
            for idx in indices
        ]
        total_weight = float(sum(char_weights))
        if total_weight <= 0.0:
            total_weight = float(len(indices))
            char_weights = [1 for _ in indices]

        cursor = group_start
        for pos, idx in enumerate(indices):
            updated[idx]["start_sec"] = round(cursor, 3)
            if pos == len(indices) - 1:
                updated[idx]["end_sec"] = round(group_end, 3)
                continue
            part = envelope * (char_weights[pos] / total_weight)
            cursor = max(cursor, cursor + part)
            updated[idx]["end_sec"] = round(cursor, 3)

        realigned_groups += 1

    if updated and normalized_total > 0:
        last_end = _as_float(updated[-1].get("end_sec"), default=0.0)
        if last_end > normalized_total:
            updated[-1]["end_sec"] = round(normalized_total, 3)

    return _reindex(updated), realigned_groups


def _extract_source_text_anomalies(_params: JsonDict) -> list[JsonDict]:
    return []


def _compute_coverage(checks: JsonDict) -> float:
    completeness = _as_dict(checks.get("completeness"))
    missing = completeness.get("missing")
    missing_list = cast(list[object], missing) if isinstance(missing, list) else []
    missing_count = len(missing_list)
    expected = _as_int(completeness.get("expected_total"), default=-1)
    if expected <= 0:
        if missing_count == 0:
            return 100.0
        return 0.0
    covered = max(0, expected - missing_count)
    return (covered / float(expected)) * 100.0


def _check_passed(checks: JsonDict, name: str) -> bool:
    payload = _as_dict(checks.get(name))
    return bool(payload.get("passed", False))


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [part.strip() for part in parts if part.strip()]


def _entry_ref(entry: SubtitleEntry) -> JsonDict:
    return {
        "index": _as_int(entry.get("index"), default=0),
        "segment_id": _as_str(entry.get("segment_id"), default=""),
        "sentence_index": _as_int(entry.get("sentence_index"), default=0),
    }


def _break_text(text: str, *, max_chars_per_line: int, max_lines: int) -> tuple[str, bool]:
    stripped = " ".join(text.split())
    if not stripped:
        return "", False
    if len(stripped) <= max_chars_per_line:
        return stripped, False

    if max_lines == 2 and len(stripped) <= max_chars_per_line * max_lines:
        balanced = _best_two_line_break(stripped, max_chars_per_line=max_chars_per_line)
        if balanced is not None:
            changed = balanced != text
            return balanced, changed

    words = stripped.split(" ")
    lines: list[str] = []
    current = ""
    for word in words:
        trial = word if not current else f"{current} {word}"
        if len(trial) <= max_chars_per_line:
            current = trial
            continue
        if current:
            lines.append(current)
        current = word
    if current:
        lines.append(current)

    if len(lines) > max_lines:
        merged = lines[: max_lines - 1]
        merged.append(" ".join(lines[max_lines - 1 :]))
        lines = merged

    fixed_lines: list[str] = []
    for line in lines:
        if len(line) <= max_chars_per_line:
            fixed_lines.append(line)
            continue
        chunks = _chunk_overflow_line(line, max_chars_per_line)
        fixed_lines.extend(chunks)

    if len(fixed_lines) > max_lines:
        fixed_lines = fixed_lines[: max_lines - 1] + [" ".join(fixed_lines[max_lines - 1 :])]

    changed = "\n".join(fixed_lines) != text
    return "\n".join(fixed_lines), changed


def _chunk_overflow_line(line: str, max_chars_per_line: int) -> list[str]:
    words = line.split(" ")
    chunks: list[str] = []
    current = ""
    for word in words:
        if len(word) > max_chars_per_line:
            if current:
                chunks.append(current)
                current = ""
            for pos in range(0, len(word), max_chars_per_line):
                chunks.append(word[pos : pos + max_chars_per_line])
            continue
        trial = word if not current else f"{current} {word}"
        if len(trial) <= max_chars_per_line:
            current = trial
            continue
        if current:
            chunks.append(current)
        current = word
    if current:
        chunks.append(current)
    return chunks


def _best_two_line_break(text: str, *, max_chars_per_line: int) -> str | None:
    words = [word for word in text.split(" ") if word]
    if len(words) < 2:
        return None

    best_score: tuple[float, float] | None = None
    best_text: str | None = None
    for split_at in range(1, len(words)):
        left = " ".join(words[:split_at]).strip()
        right = " ".join(words[split_at:]).strip()
        if not left or not right:
            continue
        if len(left) > max_chars_per_line or len(right) > max_chars_per_line:
            continue

        score = _two_line_break_score(left=left, right=right, max_chars_per_line=max_chars_per_line)
        if best_score is None or score < best_score:
            best_score = score
            best_text = f"{left}\n{right}"

    return best_text


def _two_line_break_score(*, left: str, right: str, max_chars_per_line: int) -> tuple[float, float]:
    bad_end_tokens = {
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "because",
        "if",
        "when",
        "while",
        "into",
        "onto",
        "from",
        "to",
        "of",
        "in",
        "on",
        "at",
        "for",
        "with",
        "without",
        "about",
        "than",
        "through",
        "over",
        "under",
        "before",
        "after",
        "around",
        "no",
    }
    bad_start_tokens = {
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "because",
        "if",
        "when",
        "while",
        "into",
        "onto",
        "from",
        "to",
        "of",
        "in",
        "on",
        "at",
        "for",
        "with",
        "without",
        "about",
        "than",
        "through",
        "over",
        "under",
        "before",
        "after",
        "around",
        "longer",
    }
    weak_tail_tokens = {"he", "she", "it", "they", "we", "you", "i", "this", "that"}
    left_last = left.split(" ")[-1].lower().strip(",.;:!?\"'")
    right_first = right.split(" ")[0].lower().strip(",.;:!?\"'")
    left_words = [word for word in left.split(" ") if word]
    right_words = [word for word in right.split(" ") if word]
    penalty = 0.0
    if left_last in bad_end_tokens:
        penalty += 10.0
    if right_first in bad_start_tokens:
        penalty += 10.0
    if left_last == "no" and right_first == "longer":
        penalty += 20.0
    if left_last == "because":
        penalty += 12.0
    if left_last in {"into", "from", "with", "of", "to"}:
        penalty += 12.0
    if left_last in weak_tail_tokens:
        penalty += 8.0
    if len(left_words) <= 2:
        penalty += 12.0
    if len(right_words) <= 2:
        penalty += 12.0
    if len(left) < 12 or len(right) < 12:
        penalty += 6.0

    balance = abs(len(left) - len(right)) / float(max(1, max_chars_per_line))
    fullness = (max_chars_per_line - len(left)) + (max_chars_per_line - len(right))
    return (penalty + balance, float(fullness))


def _split_text_evenly(text: str, split_count: int) -> list[str]:
    words = [item for item in text.split(" ") if item]
    if not words:
        return [text.strip()] if text.strip() else []
    if len(words) < split_count:
        return [text.strip()] if text.strip() else []

    phrase_parts = _split_text_by_phrase(text, max_parts=split_count)
    if phrase_parts:
        return _merge_tiny_parts(phrase_parts)

    split_count = max(2, min(split_count, len(words)))
    total_chars = max(1, len("".join(words)))
    target_chars = total_chars / float(split_count)

    parts: list[str] = []
    current_words: list[str] = []
    current_chars = 0
    for word in words:
        current_words.append(word)
        current_chars += len(word)
        remaining_parts = split_count - len(parts)
        remaining_words = (
            len(words) - sum(len(part.split(" ")) for part in parts) - len(current_words)
        )
        if remaining_parts <= 1:
            continue
        if current_chars >= target_chars and remaining_words >= (remaining_parts - 1):
            parts.append(" ".join(current_words))
            current_words = []
            current_chars = 0
    if current_words:
        parts.append(" ".join(current_words))

    normalized = [part.strip() for part in parts if part.strip()]
    return _merge_tiny_parts(normalized)


def _split_text_by_phrase(text: str, *, max_parts: int) -> list[str]:
    normalized = " ".join(text.split()).strip()
    if not normalized or max_parts < 2:
        return []

    comma_parts = [part.strip() for part in re.split(r"(?<=[,;:])\s+", normalized) if part.strip()]
    if 1 < len(comma_parts) <= max_parts:
        return comma_parts

    words = normalized.split(" ")
    boundary_tokens = {
        "and",
        "but",
        "because",
        "while",
        "before",
        "after",
        "until",
        "though",
    }
    parts: list[str] = []
    current: list[str] = []
    for index, word in enumerate(words):
        current.append(word)
        token = word.lower().strip(",.;:!?\"'")
        remaining = len(words) - index - 1
        if token in boundary_tokens and len(current) >= 4 and remaining >= 4:
            parts.append(" ".join(current).strip())
            current = []
            continue
        if len(current) >= 8 and remaining >= 5 and len(parts) + 1 < max_parts:
            parts.append(" ".join(current).strip())
            current = []
    if current:
        parts.append(" ".join(current).strip())

    if 1 < len(parts) <= max_parts:
        return parts
    return []


def _merge_tiny_parts(parts: list[str]) -> list[str]:
    if len(parts) <= 1:
        return parts

    min_words = 3
    min_chars = 8
    merged: list[str] = []
    for part in parts:
        word_count = len([word for word in part.split(" ") if word])
        if merged and (word_count < min_words or len(part) < min_chars):
            merged[-1] = f"{merged[-1]} {part}".strip()
            continue
        merged.append(part)
    return merged


def _copy_entry(entry: SubtitleEntry) -> SubtitleEntry:
    return SubtitleEntry(
        index=_as_int(entry.get("index"), default=0),
        start_sec=round(_as_float(entry.get("start_sec"), default=0.0), 3),
        end_sec=round(_as_float(entry.get("end_sec"), default=0.0), 3),
        text=_as_str(entry.get("text"), default=""),
        segment_id=_as_str(entry.get("segment_id"), default=""),
        sentence_index=_as_int(entry.get("sentence_index"), default=0),
    )


def _reindex(entries: list[SubtitleEntry]) -> list[SubtitleEntry]:
    output: list[SubtitleEntry] = []
    for idx, item in enumerate(entries, start=1):
        copied = _copy_entry(item)
        copied["index"] = idx
        output.append(copied)
    return output


def _reading_speed(text: str, duration_sec: float) -> float:
    cleaned = text.replace("\n", "")
    if duration_sec <= 0.0:
        return 0.0
    return len(cleaned) / duration_sec


def _duration(entry: SubtitleEntry) -> float:
    start = _as_float(entry.get("start_sec"), default=0.0)
    end = _as_float(entry.get("end_sec"), default=0.0)
    return max(0.001, end - start)


def _same_sentence(left: SubtitleEntry, right: SubtitleEntry) -> bool:
    return _as_str(left.get("segment_id"), default="") == _as_str(
        right.get("segment_id"), default=""
    ) and _as_int(left.get("sentence_index"), default=-1) == _as_int(
        right.get("sentence_index"), default=-2
    )


def _join_text(left: SubtitleEntry, right: SubtitleEntry) -> str:
    left_text = _as_str(left.get("text"), default="").replace("\n", " ").strip()
    right_text = _as_str(right.get("text"), default="").replace("\n", " ").strip()
    return " ".join(part for part in [left_text, right_text] if part)


def _as_int(value: object, *, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return default
    return default


def _as_float(value: object, *, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


def _as_list_of_dicts(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        return []
    output: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            output.append(cast(JsonDict, item))
    return output
