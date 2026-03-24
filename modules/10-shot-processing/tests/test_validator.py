from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging

from lib.validator import validate_processed_shots


def _logger() -> logging.Logger:
    return logging.getLogger("test")


def test_all_ok() -> None:
    reports = [
        {"status": "ok", "black_frame_warning": False, "resolution_mismatch": False},
        {"status": "ok", "black_frame_warning": False, "resolution_mismatch": False},
    ]
    result = validate_processed_shots(
        reports=reports, target_width=1280, target_height=720, logger=_logger()
    )
    assert result["total_shots"] == 2
    assert result["succeeded"] == 2
    assert result["failed"] == 0
    assert result["success_rate_pct"] == 100.0


def test_mixed_results() -> None:
    reports = [
        {"status": "ok", "black_frame_warning": False, "resolution_mismatch": False},
        {"status": "failed", "black_frame_warning": False, "resolution_mismatch": False},
        {"status": "skipped", "black_frame_warning": False, "resolution_mismatch": False},
    ]
    result = validate_processed_shots(
        reports=reports, target_width=1280, target_height=720, logger=_logger()
    )
    assert result["total_shots"] == 3
    assert result["succeeded"] == 1
    assert result["failed"] == 1
    assert result["skipped"] == 1
    assert round(result["success_rate_pct"], 1) == 33.3


def test_empty() -> None:
    result = validate_processed_shots(
        reports=[], target_width=1280, target_height=720, logger=_logger()
    )
    assert result["total_shots"] == 0


def test_black_frame_warnings() -> None:
    reports = [
        {"status": "ok", "black_frame_warning": True, "resolution_mismatch": False},
        {"status": "ok", "black_frame_warning": True, "resolution_mismatch": True},
    ]
    result = validate_processed_shots(
        reports=reports, target_width=1280, target_height=720, logger=_logger()
    )
    assert result["black_frame_warnings"] == 2
    assert result["resolution_mismatches"] == 1
