from __future__ import annotations

import logging
from pathlib import Path

JsonDict = dict[str, object]


def validate_processed_shots(
    *,
    reports: list[JsonDict],
    target_width: int,
    target_height: int,
    logger: logging.Logger,
) -> JsonDict:
    total = len(reports)
    succeeded = sum(1 for r in reports if r.get("status") == "ok")
    failed = sum(1 for r in reports if r.get("status") == "failed")
    skipped = sum(1 for r in reports if r.get("status") == "skipped")
    black_frame_warnings = sum(1 for r in reports if r.get("black_frame_warning"))
    resolution_mismatches = sum(1 for r in reports if r.get("resolution_mismatch"))

    if total == 0:
        logger.warning("No shots to validate")

    return {
        "total_shots": total,
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
        "success_rate_pct": round(100.0 * succeeded / max(1, total), 1),
        "black_frame_warnings": black_frame_warnings,
        "resolution_mismatches": resolution_mismatches,
        "target_resolution": f"{target_width}x{target_height}",
    }
