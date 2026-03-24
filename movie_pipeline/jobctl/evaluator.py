"""Gate 评估引擎 — 执行 gate 规则检查并生成结果。

Author: Jimi
"""

from __future__ import annotations

import json
from dataclasses import replace
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from movie_pipeline.jobctl.constants import FILESYSTEM_SOURCE
from movie_pipeline.jobctl.gate_loader import Check, GateConfig

_MISSING = object()


@dataclass(frozen=True, slots=True)
class CheckResult:
    check_id: str
    passed: bool
    severity: str  # "error" | "warn"
    actual: object
    expected: object
    message: str


@dataclass(frozen=True, slots=True)
class GateResult:
    gate_id: str
    gate_type: str  # "hard" | "soft"
    stage: str
    status: str  # "pass" | "soft_fail" | "hard_fail"
    degraded: bool
    checks: list[CheckResult]
    failed_checks: list[str]
    warn_checks: list[str]
    checked_at: str


_VALID_SEVERITIES = frozenset({"error", "warn"})


def evaluate_gate(
    gate: GateConfig,
    artifacts_dir: Path,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> GateResult:
    """执行 gate 评估，返回 GateResult。"""
    source_cache: dict[str, Any] = {}
    check_results: list[CheckResult] = []

    for check in gate.checks:
        effective_check = _apply_override(check, overrides)
        result = _evaluate_check(effective_check, gate, artifacts_dir, source_cache)
        check_results.append(result)

    failed = [r.check_id for r in check_results if not r.passed and r.severity == "error"]
    warned = [r.check_id for r in check_results if not r.passed and r.severity == "warn"]

    if failed:
        status = "hard_fail" if gate.gate_type == "hard" else "soft_fail"
        degraded = gate.gate_type == "soft"
    else:
        status = "pass"
        degraded = False

    return GateResult(
        gate_id=gate.gate_id,
        gate_type=gate.gate_type,
        stage=gate.stage,
        status=status,
        degraded=degraded,
        checks=check_results,
        failed_checks=failed,
        warn_checks=warned,
        checked_at=datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    )


def _apply_override(
    check: Check,
    overrides: dict[str, dict[str, Any]] | None,
) -> Check:
    if overrides is None or check.id not in overrides:
        return replace(check, severity=_normalize_severity(check.severity, check.id))

    override = overrides[check.id]
    return replace(
        check,
        expect=override.get("expect", check.expect),
        severity=_normalize_severity(override.get("severity", check.severity), check.id),
    )


def _normalize_severity(value: object, check_id: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Invalid severity for check '{check_id}': {value!r}")
    severity = value.strip().lower()
    if severity not in _VALID_SEVERITIES:
        raise ValueError(
            f"Invalid severity for check '{check_id}': {value!r} (expected one of ['error', 'warn'])"
        )
    return severity


def _evaluate_check(
    check: Check,
    gate: GateConfig,
    artifacts_dir: Path,
    source_cache: dict[str, Any],
) -> CheckResult:
    if check.source == FILESYSTEM_SOURCE:
        return _evaluate_filesystem_check(check, artifacts_dir)

    data = _load_source(check.source, gate, artifacts_dir, source_cache)
    if data is _MISSING:
        return CheckResult(
            check_id=check.id,
            passed=False,
            severity=check.severity,
            actual=None,
            expected=check.expect,
            message=f"source file not found for '{check.source}'",
        )

    actual = _resolve_path(data, check.path)

    if check.op == "exists":
        passed = actual is not _MISSING
        return CheckResult(
            check_id=check.id,
            passed=passed,
            severity=check.severity,
            actual=actual if actual is not _MISSING else None,
            expected=check.expect,
            message="" if passed else f"path not found: {check.path}",
        )

    passed, message = _compare(actual, check.op, check.expect)
    return CheckResult(
        check_id=check.id,
        passed=passed,
        severity=check.severity,
        actual=actual if actual is not _MISSING else None,
        expected=check.expect,
        message=message,
    )


def _evaluate_filesystem_check(check: Check, artifacts_dir: Path) -> CheckResult:
    target = artifacts_dir / check.path
    passed = target.exists()
    return CheckResult(
        check_id=check.id,
        passed=passed,
        severity=check.severity,
        actual=str(target),
        expected=check.expect,
        message="" if passed else f"file not found: {target}",
    )


def _load_source(
    source_key: str,
    gate: GateConfig,
    artifacts_dir: Path,
    cache: dict[str, Any],
) -> Any:
    """加载 source JSON 文件，带缓存。返回 _MISSING 表示文件不存在。"""
    if source_key in cache:
        return cache[source_key]

    source_ref = gate.sources[source_key]
    file_path = artifacts_dir / source_ref.module / source_ref.file

    if not file_path.exists():
        cache[source_key] = _MISSING
        return _MISSING

    with file_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    cache[source_key] = data
    return data


def _resolve_path(data: Any, path: str) -> Any:
    """按点号路径提取 JSON 值。返回 _MISSING 表示路径不存在。"""
    current = data
    for key in path.split("."):
        if isinstance(current, dict) and key in current:
            current = current[key]
        else:
            return _MISSING
    return current


def _compare(actual: Any, op: str, expect: Any) -> tuple[bool, str]:
    if actual is _MISSING:
        return False, "path not found"

    if op == "eq":
        passed = actual == expect
        return passed, "" if passed else f"expected {expect!r}, got {actual!r}"

    if op == "neq":
        passed = actual != expect
        return passed, "" if passed else f"expected != {expect!r}, got {actual!r}"

    if op in ("gt", "gte", "lt", "lte", "between"):
        if not isinstance(actual, (int, float)):
            return False, f"type mismatch: expected number, got {type(actual).__name__}"
        return _compare_numeric(actual, op, expect)

    if op == "contains":
        return _compare_contains(actual, expect)

    if op == "not_contains":
        if not isinstance(actual, (str, list)):
            return (
                False,
                f"type mismatch: not_contains requires str or list, got {type(actual).__name__}",
            )
        if isinstance(actual, str) and not isinstance(expect, str):
            return False, f"type mismatch: actual is str but expect is {type(expect).__name__}"
        contained = expect in actual
        return not contained, "" if not contained else f"{expect!r} found in {actual!r}"

    if op == "exists":
        return True, ""

    return False, f"unknown op: {op}"


def _compare_numeric(actual: int | float, op: str, expect: Any) -> tuple[bool, str]:
    if op == "gt":
        passed = actual > expect
        return passed, "" if passed else f"expected > {expect}, got {actual}"
    if op == "gte":
        passed = actual >= expect
        return passed, "" if passed else f"expected >= {expect}, got {actual}"
    if op == "lt":
        passed = actual < expect
        return passed, "" if passed else f"expected < {expect}, got {actual}"
    if op == "lte":
        passed = actual <= expect
        return passed, "" if passed else f"expected <= {expect}, got {actual}"
    if op == "between":
        low, high = expect[0], expect[1]
        passed = low <= actual <= high
        return passed, "" if passed else f"expected {low} <= value <= {high}, got {actual}"
    return False, f"unknown numeric op: {op}"


def _compare_contains(actual: Any, expect: Any) -> tuple[bool, str]:
    if isinstance(actual, str):
        if not isinstance(expect, str):
            return False, f"type mismatch: actual is str but expect is {type(expect).__name__}"
        passed = expect in actual
        return passed, "" if passed else f"{expect!r} not found in {actual!r}"
    if isinstance(actual, list):
        passed = expect in actual
        return passed, "" if passed else f"{expect!r} not in list"
    return False, f"type mismatch: contains requires str or list, got {type(actual).__name__}"
