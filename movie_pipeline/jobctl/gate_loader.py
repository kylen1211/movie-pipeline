"""Gate YAML 加载器 — 从 gates/ 目录加载并校验 gate 规则。

Author: Jimi
"""

from __future__ import annotations

from dataclasses import dataclass

import yaml

from movie_pipeline.core.paths import PROJECT_ROOT
from movie_pipeline.jobctl.constants import FILESYSTEM_SOURCE, GATE_STAGE, STAGE_ORDER

GATES_DIR = PROJECT_ROOT / "gates"

VALID_OPS = frozenset(
    {"eq", "neq", "gt", "gte", "lt", "lte", "between", "exists", "contains", "not_contains"}
)
VALID_GATE_TYPES = frozenset({"hard", "soft"})
VALID_SEVERITIES = frozenset({"error", "warn"})


class GateConfigError(Exception):
    """Gate YAML 配置校验失败。"""


@dataclass(frozen=True, slots=True)
class SourceRef:
    module: str
    file: str


@dataclass(frozen=True, slots=True)
class Check:
    id: str
    source: str
    path: str
    op: str
    expect: object
    severity: str  # "error" | "warn"
    description: str


@dataclass(frozen=True, slots=True)
class GateConfig:
    gate_id: str
    stage: str
    gate_type: str  # "hard" | "soft"
    description: str
    sources: dict[str, SourceRef]
    checks: list[Check]


def load_gate(gate_id: str) -> GateConfig:
    """从 gates/{gate_id}.yaml 加载并校验 gate 规则。

    Raises:
        FileNotFoundError: YAML 文件不存在
        GateConfigError: YAML 格式/字段校验失败
    """
    yaml_path = GATES_DIR / f"{gate_id}.yaml"
    if not yaml_path.exists():
        raise FileNotFoundError(f"Gate YAML not found: {yaml_path}")

    with yaml_path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    if not isinstance(raw, dict):
        raise GateConfigError(f"Gate YAML must be a mapping, got {type(raw).__name__}")

    return _parse_and_validate(raw, gate_id)


def _parse_and_validate(raw: dict[str, object], expected_gate_id: str) -> GateConfig:
    """解析原始 YAML dict 并执行全量校验。"""
    gate_id = raw.get("gate_id")
    if not isinstance(gate_id, str) or not gate_id:
        raise GateConfigError("Missing or invalid 'gate_id'")
    if gate_id != expected_gate_id:
        raise GateConfigError(
            f"gate_id mismatch: YAML says '{gate_id}', expected '{expected_gate_id}'"
        )
    if gate_id not in GATE_STAGE:
        raise GateConfigError(f"gate_id '{gate_id}' not in GATE_STAGE mapping")

    stage = raw.get("stage")
    if not isinstance(stage, str) or stage not in STAGE_ORDER:
        raise GateConfigError(f"Invalid stage '{stage}', must be one of {STAGE_ORDER}")
    # gate_id ↔ stage 一致性（M3 修复）
    expected_stage = GATE_STAGE[gate_id]
    if stage != expected_stage:
        raise GateConfigError(
            f"gate_id '{gate_id}' should map to stage '{expected_stage}', "
            f"but YAML declares '{stage}'"
        )

    gate_type = raw.get("type")
    if not isinstance(gate_type, str) or gate_type not in VALID_GATE_TYPES:
        raise GateConfigError(f"Invalid type '{gate_type}', must be 'hard' or 'soft'")

    description = str(raw.get("description", ""))

    raw_sources = raw.get("sources")
    if not isinstance(raw_sources, dict) or not raw_sources:
        raise GateConfigError("Missing or empty 'sources'")
    sources: dict[str, SourceRef] = {}
    for key, val in raw_sources.items():
        if not isinstance(val, dict):
            raise GateConfigError(f"Source '{key}' must be a mapping")
        module = val.get("module")
        file = val.get("file")
        if not isinstance(module, str) or not isinstance(file, str):
            raise GateConfigError(f"Source '{key}' must have 'module' and 'file' string fields")
        sources[str(key)] = SourceRef(module=module, file=file)

    raw_checks = raw.get("checks")
    if not isinstance(raw_checks, list) or not raw_checks:
        raise GateConfigError("Missing or empty 'checks'")

    checks: list[Check] = []
    seen_check_ids: set[str] = set()
    for i, raw_check in enumerate(raw_checks):
        if not isinstance(raw_check, dict):
            raise GateConfigError(f"Check #{i} must be a mapping")
        check = _parse_check(raw_check, i, sources)
        if check.id in seen_check_ids:
            raise GateConfigError(f"Duplicate check id '{check.id}' in gate '{gate_id}'")
        seen_check_ids.add(check.id)
        checks.append(check)

    return GateConfig(
        gate_id=gate_id,
        stage=stage,
        gate_type=gate_type,
        description=description,
        sources=sources,
        checks=checks,
    )


def _parse_check(
    raw: dict[str, object],
    index: int,
    sources: dict[str, SourceRef],
) -> Check:
    """解析并校验单个 check。"""
    check_id = raw.get("id")
    if not isinstance(check_id, str) or not check_id:
        raise GateConfigError(f"Check #{index}: missing or invalid 'id'")

    source = raw.get("source")
    if not isinstance(source, str) or not source:
        raise GateConfigError(f"Check '{check_id}': missing 'source'")
    # $filesystem 跳过 sources 引用校验
    if source != FILESYSTEM_SOURCE and source not in sources:
        raise GateConfigError(f"Check '{check_id}': source '{source}' not declared in sources")

    path = raw.get("path")
    if not isinstance(path, str) or not path:
        raise GateConfigError(f"Check '{check_id}': missing 'path'")

    op = raw.get("op")
    if not isinstance(op, str) or op not in VALID_OPS:
        raise GateConfigError(f"Check '{check_id}': invalid op '{op}', must be one of {VALID_OPS}")

    # $filesystem source 只能用 exists 操作符
    if source == FILESYSTEM_SOURCE and op != "exists":
        raise GateConfigError(
            f"Check '{check_id}': $filesystem source only supports 'exists' op, got '{op}'"
        )

    expect = raw.get("expect")

    if op == "between":
        if not isinstance(expect, list) or len(expect) != 2:
            raise GateConfigError(
                f"Check '{check_id}': 'between' op requires expect to be [min, max]"
            )

    severity = str(raw.get("severity", "error"))
    if severity not in VALID_SEVERITIES:
        raise GateConfigError(
            f"Check '{check_id}': invalid severity '{severity}', must be 'error' or 'warn'"
        )

    description = str(raw.get("description", ""))

    return Check(
        id=check_id,
        source=source,
        path=path,
        op=op,
        expect=expect,
        severity=severity,
        description=description,
    )
