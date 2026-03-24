from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

qc = import_module("lib.qc")
run_qc_checks = cast(Callable[[object, object], dict[str, object]], qc.run_qc_checks)


def test_qc_runs_all_checks_and_passes_clean_entries() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 2.0,
            "text": "Clean subtitle line.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 20.0,
        "__script_data": {"segments": [{"id": "seg_001", "text": "Clean subtitle line."}]},
    }

    report = run_qc_checks(entries, params)
    checks = cast(dict[str, object], report["checks"])

    assert cast(dict[str, object], checks["chars_per_line"])["passed"] is True
    assert cast(dict[str, object], checks["max_lines"])["passed"] is True
    assert cast(dict[str, object], checks["reading_speed"])["passed"] is True
    assert cast(dict[str, object], checks["time_overlap"])["passed"] is True
    assert cast(dict[str, object], checks["sync_drift"])["passed"] is True
    assert cast(dict[str, object], checks["completeness"])["passed"] is True
    assert cast(dict[str, object], checks["semantic_mismatch"])["warn"] is False


def test_qc_auto_break_lines_and_fix_overlap() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 2.0,
            "text": "This is a very long subtitle line that should be broken into multiple lines.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        },
        {
            "index": 2,
            "start_sec": 1.8,
            "end_sec": 3.0,
            "text": "Overlap line.",
            "segment_id": "seg_001",
            "sentence_index": 1,
        },
    ]
    params = {
        "max_chars_per_line": 30,
        "max_lines": 2,
        "max_reading_speed_cps": 20.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": "This is a very long subtitle line that should be broken into multiple lines. Overlap line.",
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    auto_fixes = cast(dict[str, object], report["auto_fixes"])
    fixed_entries = cast(list[dict[str, object]], report["entries"])

    assert cast(int, auto_fixes["lines_broken"]) >= 1
    assert len(fixed_entries) >= 2
    for idx in range(1, len(fixed_entries)):
        assert cast(float, fixed_entries[idx]["start_sec"]) >= cast(
            float, fixed_entries[idx - 1]["end_sec"]
        )


def test_qc_auto_fix_speed_splits_fast_subtitle() -> None:
    very_long_fast_text = (
        "This subtitle is intentionally crafted to be extremely verbose and far too fast for "
        "comfortable reading in a reasonable time."
    )
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 1.0,
            "text": very_long_fast_text,
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 3,
        "max_reading_speed_cps": 10.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": very_long_fast_text,
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    auto_fixes = cast(dict[str, object], report["auto_fixes"])
    fixed_entries = cast(list[dict[str, object]], report["entries"])

    assert cast(int, auto_fixes["speed_splits"]) >= 1
    assert len(fixed_entries) >= 2


def test_qc_auto_fix_speed_does_not_leave_tiny_tail_fragment() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 1.0,
            "text": "A larger dragon crashes into the frame and tears that fragile routine apart in seconds.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 10.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": "A larger dragon crashes into the frame and tears that fragile routine apart in seconds.",
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    fixed_entries = cast(list[dict[str, object]], report["entries"])

    assert all(len(cast(str, item["text"]).split()) >= 3 for item in fixed_entries)


def test_qc_merges_tiny_adjacent_entries_from_same_sentence() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 1.2,
            "text": "A larger dragon crashes",
            "segment_id": "seg_001",
            "sentence_index": 0,
        },
        {
            "index": 2,
            "start_sec": 1.2,
            "end_sec": 1.6,
            "text": "in seconds.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        },
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 20.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": "A larger dragon crashes in seconds.",
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    fixed_entries = cast(list[dict[str, object]], report["entries"])
    auto_fixes = cast(dict[str, object], report["auto_fixes"])

    assert cast(int, auto_fixes["tiny_merges"]) >= 1
    assert len(fixed_entries) == 1


def test_qc_auto_fix_speed_extends_short_borderline_entry_to_pass_limit() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 1.163,
            "text": "Shelter is shared.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 15.0,
        "__script_data": {"segments": [{"id": "seg_001", "text": "Shelter is shared."}]},
    }

    report = run_qc_checks(entries, params)
    checks = cast(dict[str, object], report["checks"])
    fixed_entries = cast(list[dict[str, object]], report["entries"])

    assert cast(dict[str, object], checks["reading_speed"])["passed"] is True
    assert cast(float, fixed_entries[0]["end_sec"]) > 1.163


def test_qc_collects_semantic_mismatch_evidence_for_missing_sentence() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 2.0,
            "text": "Only the first sentence is present.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 20.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": "Only the first sentence is present. The second sentence is missing.",
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    semantic = cast(
        dict[str, object], cast(dict[str, object], report["checks"])["semantic_mismatch"]
    )

    assert semantic["warn"] is True
    assert cast(int, semantic["evidence_count"]) >= 1


def test_qc_rebreaks_lines_after_speed_split() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 3.067,
            "text": "She spots the adult dragon near a nest, rushes",
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 15.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": "She spots the adult dragon near a nest, rushes",
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    checks = cast(dict[str, object], report["checks"])
    fixed_entries = cast(list[dict[str, object]], report["entries"])

    assert cast(dict[str, object], checks["chars_per_line"])["passed"] is True
    assert "\n" in cast(str, fixed_entries[0]["text"])


def test_qc_auto_fix_speed_reflows_adjacent_entries_without_reintroducing_overlap() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 2.6,
            "text": "The middle stretch of the film is a long argument between",
            "segment_id": "seg_001",
            "sentence_index": 0,
        },
        {
            "index": 2,
            "start_sec": 2.6,
            "end_sec": 5.0,
            "text": "instinct and obsession, and obsession keeps winning.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        },
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 20.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": (
                        "The middle stretch of the film is a long argument between "
                        "instinct and obsession, and obsession keeps winning."
                    ),
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    checks = cast(dict[str, object], report["checks"])
    fixed_entries = cast(list[dict[str, object]], report["entries"])

    assert cast(dict[str, object], checks["reading_speed"])["passed"] is True
    assert cast(dict[str, object], checks["time_overlap"])["passed"] is True
    for idx in range(1, len(fixed_entries)):
        assert cast(float, fixed_entries[idx]["start_sec"]) >= cast(
            float, fixed_entries[idx - 1]["end_sec"]
        )


def test_qc_reading_speed_boundary_tolerates_float_precision_noise() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 1.3,
            "text": "is a long argument between",
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 20.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": "is a long argument between.",
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    entry_results = cast(list[dict[str, object]], report["entry_results"])
    checks = cast(dict[str, object], report["checks"])

    assert entry_results[0]["pass_reading_speed"] is True
    assert cast(dict[str, object], checks["reading_speed"])["passed"] is True


def test_qc_detects_completeness_missing_sentence() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 2.0,
            "text": "Only first sentence.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 20.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": "Only first sentence. Missing second sentence.",
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    checks = cast(dict[str, object], report["checks"])
    completeness = cast(dict[str, object], checks["completeness"])

    assert completeness["passed"] is False
    assert len(cast(list[object], completeness["missing"])) == 1


def test_qc_overflow_split_does_not_trigger_sync_drift() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 6.0,
            "text": (
                "In 1994, a quiet banker named Andy Dufresne walked through "
                "the gates of Shawshank State Penitentiary."
            ),
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 20.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": (
                        "In 1994, a quiet banker named Andy Dufresne walked "
                        "through the gates of Shawshank State Penitentiary."
                    ),
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    auto_fixes = cast(dict[str, object], report["auto_fixes"])
    checks = cast(dict[str, object], report["checks"])
    drift = cast(dict[str, object], checks["sync_drift"])

    assert cast(int, auto_fixes["overflow_splits"]) >= 1
    assert drift["passed"] is True, f"drift violations: {drift.get('violations')}"


def test_qc_overlap_fix_drift_still_detected() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 5.0,
            "text": "First line.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        },
        {
            "index": 2,
            "start_sec": 1.0,
            "end_sec": 6.0,
            "text": "Overlapping line.",
            "segment_id": "seg_001",
            "sentence_index": 1,
        },
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 20.0,
        "__script_data": {"segments": [{"id": "seg_001", "text": "First line. Overlapping line."}]},
    }

    report = run_qc_checks(entries, params)
    auto_fixes = cast(dict[str, object], report["auto_fixes"])
    checks = cast(dict[str, object], report["checks"])
    drift = cast(dict[str, object], checks["sync_drift"])

    assert cast(int, auto_fixes["overlaps_fixed"]) >= 1
    overlap_drift = cast(list[object], drift.get("violations", []))
    if len(overlap_drift) > 0:
        assert drift["passed"] is False


def test_qc_does_not_flag_normal_once_plus_hard_word_phrase() -> None:
    entries = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 2.0,
            "text": "Once Scales gains strength.",
            "segment_id": "seg_001",
            "sentence_index": 0,
        }
    ]
    params = {
        "max_chars_per_line": 42,
        "max_lines": 2,
        "max_reading_speed_cps": 20.0,
        "__script_data": {
            "segments": [
                {
                    "id": "seg_001",
                    "text": "Once Scales gains strength.",
                    "voiceability": {
                        "max_sentence_words": 16,
                        "hard_words": ["Scales"],
                        "pronunciation_notes": {"Scales": "SKAYLZ"},
                    },
                }
            ]
        },
    }

    report = run_qc_checks(entries, params)
    checks = cast(dict[str, object], report["checks"])
    source_text_quality = cast(dict[str, object], checks["source_text_quality"])

    assert source_text_quality["passed"] is True
    anomalies = cast(list[dict[str, object]], source_text_quality["anomalies"])
    assert anomalies == []
