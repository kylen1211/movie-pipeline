from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

from movie_pipeline.core.events import append_event
from movie_pipeline.core.hashing import file_sha256
from movie_pipeline.core.job import generate_run_id, read_job, write_job
from movie_pipeline.core.paths import get_artifacts_dir, get_run_dir
from movie_pipeline.core.profile import load_content_profile
from movie_pipeline.core.result import read_result
from movie_pipeline.core.schema import validate_job
from movie_pipeline.jobctl.constants import (
    STAGE_GATES,
    STAGE_MODULES,
    STAGE_ORDER,
)

if TYPE_CHECKING:
    from movie_pipeline.jobctl.evaluator import GateResult
    from movie_pipeline.jobctl.gate_loader import GateConfig

JsonDict = dict[str, object]

LANGUAGE_PRESETS: dict[str, JsonDict] = {
    "en_only": cast(
        JsonDict,
        {
            "source": "auto",
            "script": "en",
            "voiceover": "en",
            "subtitles": [{"lang": "en", "position": "bottom"}],
        },
    ),
    "zh_commentary": cast(
        JsonDict,
        {
            "source": "auto",
            "script": "zh",
            "voiceover": "zh",
            "subtitles": [{"lang": "zh", "position": "bottom"}],
        },
    ),
    "bilingual_en_script": cast(
        JsonDict,
        {
            "source": "auto",
            "script": "en",
            "voiceover": "en",
            "subtitles": [{"lang": "en", "position": "bottom"}, {"lang": "zh", "position": "top"}],
        },
    ),
    "bilingual_zh_script": cast(
        JsonDict,
        {
            "source": "auto",
            "script": "zh",
            "voiceover": "zh",
            "subtitles": [{"lang": "zh", "position": "bottom"}, {"lang": "en", "position": "top"}],
        },
    ),
}


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _module_stage(module_name: str) -> str:
    if len(module_name) < 2 or not module_name[:2].isdigit():
        raise ValueError(f"Invalid module name: {module_name}")
    index = int(module_name[:2])
    if index == 0:
        return "P0"
    if 1 <= index <= 4:
        return "P1"
    if 5 <= index <= 8:
        return "P2"
    if 9 <= index <= 14:
        return "P3"
    if index == 17:
        return "P4"
    if index in {15, 16, 18}:
        return "P5"
    raise ValueError(f"Unsupported module index for stage mapping: {module_name}")


def _compute_outputs_hash(result_data: JsonDict) -> str:
    payload = json.dumps(result_data.get("outputs", []), sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _invalidate_stage_gate_state(stage_data: JsonDict) -> None:
    stage_data["gates"] = cast(JsonDict, {})
    stage_data.pop("gate", None)
    stage_data.pop("approved_at", None)


def _validate_stage_artifact_consistency(stage_data: JsonDict) -> None:
    modules = cast(dict[str, JsonDict], stage_data.get("modules", {}))
    for module_name, module_state in modules.items():
        status = str(module_state.get("status", ""))
        if status != "done":
            continue
        result_path = module_state.get("result_path")
        if not isinstance(result_path, str) or not result_path:
            continue
        result_data = read_result(Path(result_path))
        module_ok = bool(result_data.get("ok", False))
        error_value = result_data.get("error")
        is_degradable = (
            not module_ok
            and isinstance(error_value, dict)
            and error_value.get("tier") == "degradable"
        )
        if not module_ok and not is_degradable:
            raise ValueError(
                f"Module {module_name} result at {result_path} is no longer successful; rerun merge/checkpoint"
            )


def _next_stage(stage: str) -> str:
    if stage not in STAGE_ORDER:
        return stage
    idx = STAGE_ORDER.index(stage)
    if idx == len(STAGE_ORDER) - 1:
        return "completed"
    return STAGE_ORDER[idx + 1]


def _to_int(value: object, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return default


def _validate_language_preset(language_config: JsonDict) -> list[str]:
    """校验语言配置，返回 warning 列表。重复 lang/position 直接报错。"""
    warnings: list[str] = []
    subtitles = language_config.get("subtitles")
    if isinstance(subtitles, list) and len(subtitles) > 1:
        langs = [str(s.get("lang", "")) for s in subtitles if isinstance(s, dict)]
        positions = [str(s.get("position", "")) for s in subtitles if isinstance(s, dict)]
        if len(langs) != len(set(langs)):
            raise ValueError(f"Duplicate subtitle lang in preset: {langs}")
        if len(positions) != len(set(positions)):
            raise ValueError(f"Duplicate subtitle position in preset: {positions}")

    script = str(language_config.get("script", "en"))
    voiceover = str(language_config.get("voiceover", "en"))
    if script != voiceover:
        warnings.append(f"script ({script}) != voiceover ({voiceover})")

    if isinstance(subtitles, list) and len(subtitles) == 1:
        sub_lang = str(subtitles[0].get("lang", "")) if isinstance(subtitles[0], dict) else ""
        if sub_lang != script:
            warnings.append(
                f"single subtitle lang ({sub_lang}) != script ({script}), translation needed"
            )

    return warnings


def cmd_init(
    movie_path: str,
    run_id: str | None = None,
    language_preset: str | None = None,
) -> str:
    movie = Path(movie_path).expanduser().resolve()
    if not movie.exists():
        raise FileNotFoundError(f"Movie file not found: {movie}")

    language_config: JsonDict | None = None
    if language_preset is not None:
        if language_preset not in LANGUAGE_PRESETS:
            raise ValueError(
                f"Unknown language preset '{language_preset}', "
                f"available: {sorted(LANGUAGE_PRESETS.keys())}"
            )
        language_config = LANGUAGE_PRESETS[language_preset]
        warnings = _validate_language_preset(language_config)
        for w in warnings:
            print(f"WARNING: {w}")

    final_run_id = run_id or generate_run_id()
    run_dir = get_run_dir(final_run_id)
    _ = run_dir.mkdir(parents=True, exist_ok=True)
    _ = (run_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    _ = (run_dir / "logs").mkdir(parents=True, exist_ok=True)

    now = _utc_now_iso()
    stages: dict[str, JsonDict] = {
        stage: {"status": "pending", "modules": cast(JsonDict, {})} for stage in STAGE_ORDER
    }
    job_data: JsonDict = {
        "schema_version": "1.0",
        "run_id": final_run_id,
        "movie": cast(JsonDict, {"path": str(movie), "sha256": file_sha256(movie)}),
        "created_at": now,
        "updated_at": now,
        "current_stage": "P0",
        "stages": cast(JsonDict, stages),
    }

    config: JsonDict = {"features": cast(JsonDict, {"content_classification": True})}
    if language_config is not None:
        config["language"] = language_config
    job_data["config"] = config

    write_job(final_run_id, job_data)
    append_event(
        final_run_id,
        {
            "event": "job_created",
            "run_id": final_run_id,
            "movie_path": str(movie),
            "language_preset": language_preset,
        },
    )
    print(final_run_id)
    return final_run_id


def cmd_merge_result(run_id: str, module_name: str, result_path: str) -> None:
    result_file = Path(result_path).expanduser().resolve()
    result_data = read_result(result_file)
    result_module_name = str(result_data.get("module_name", ""))
    if result_module_name != module_name:
        raise ValueError("module_name does not match result.json content")

    stage = _module_stage(module_name)
    job_data = read_job(run_id)
    stages = cast(dict[str, JsonDict], job_data["stages"])
    stage_data = stages[stage]
    modules = cast(dict[str, JsonDict], stage_data["modules"])

    module_ok = bool(result_data.get("ok", False))
    error_value = result_data.get("error")
    is_degradable = (
        not module_ok and isinstance(error_value, dict) and error_value.get("tier") == "degradable"
    )
    module_status = "done" if (module_ok or is_degradable) else "failed"
    module_state: JsonDict = {
        "status": module_status,
        "attempt": _to_int(result_data.get("attempt", 1), 1),
        "inputs_hash": str(result_data.get("inputs_hash", "")),
        "outputs_hash": _compute_outputs_hash(result_data),
        "result_path": str(result_file),
    }
    if not module_ok and isinstance(error_value, dict):
        module_state["error"] = cast(JsonDict, error_value)
    modules[module_name] = module_state
    _invalidate_stage_gate_state(stage_data)

    expected_modules = _expected_stage_modules(job_data, stage)
    if all(modules.get(name, {}).get("status") == "done" for name in expected_modules):
        stage_data["status"] = "done"
        if str(job_data.get("current_stage", "")) == stage:
            job_data["current_stage"] = _next_stage(stage)
    elif module_status == "failed":
        stage_data["status"] = "failed"
    else:
        stage_data["status"] = "running"

    job_data["updated_at"] = _utc_now_iso()
    write_job(run_id, job_data)
    append_event(
        run_id,
        {
            "event": "module_end",
            "run_id": run_id,
            "stage": stage,
            "module": module_name,
            "ok": module_ok,
            "result_path": str(result_file),
        },
    )


def cmd_validate(run_id: str, strict: bool = False) -> None:
    job_data = read_job(run_id)
    stages = cast(dict[str, JsonDict], job_data["stages"])
    for stage_data in stages.values():
        _validate_stage_artifact_consistency(stage_data)
    validate_job(job_data)

    if strict:
        current_stage = str(job_data["current_stage"])
        if current_stage in STAGE_ORDER:
            idx = STAGE_ORDER.index(current_stage)
            if idx > 0:
                prev_stage = STAGE_ORDER[idx - 1]
                prev_status = str(stages[prev_stage]["status"])
                if prev_status != "approved":
                    raise ValueError(
                        f"Strict validate failed: prerequisite {prev_stage} is not approved"
                    )
        elif current_stage == "completed":
            if str(stages["P5"]["status"]) != "approved":
                raise ValueError("Strict validate failed: P5 is not approved")

    print(f"Validation passed for {run_id} (strict={strict})")


def get_stage_gate_results(stage_data: JsonDict) -> dict[str, JsonDict]:
    """兼容读取 stage 的全部 gate 结果。

    gates 键存在即以其为准（含空 dict），仅当 gates 键完全不存在时 fallback 到旧 gate 字段。
    所有读取 gate 结果的代码必须通过此函数，不得直接访问 stage_data["gates"] 或 stage_data["gate"]。
    """
    if "gates" in stage_data:
        return cast(dict[str, JsonDict], stage_data["gates"])

    if "gate" in stage_data and stage_data["gate"]:
        old_gate = cast(JsonDict, stage_data["gate"])
        gate_id = str(old_gate.get("gate_id", "unknown"))
        return {gate_id: old_gate}

    return {}


def _gate_result_to_dict(result: GateResult) -> JsonDict:
    checks_dict: JsonDict = {}
    for cr in result.checks:
        if cr.actual is not None and isinstance(cr.expected, (int, float, list)):
            checks_dict[cr.check_id] = cast(
                JsonDict,
                {
                    "value": cr.actual,
                    "threshold": cr.expected,
                    "passed": cr.passed,
                },
            )
        else:
            checks_dict[cr.check_id] = "pass" if cr.passed else "fail"

    return cast(
        JsonDict,
        {
            "gate_id": result.gate_id,
            "type": result.gate_type,
            "quality": cast(
                JsonDict,
                {
                    "status": result.status,
                    "degraded": result.degraded,
                    "checks": checks_dict,
                },
            ),
            "checked_at": result.checked_at,
        },
    )


def _get_gate_required_modules(gate: GateConfig) -> list[str]:
    return list({src.module for src in gate.sources.values()})


def _content_classification_enabled(job_data: JsonDict) -> bool:
    config = job_data.get("config")
    if not isinstance(config, dict):
        return False
    features = config.get("features")
    if not isinstance(features, dict):
        return False
    return features.get("content_classification") is True


def _expected_stage_modules(job_data: JsonDict, stage: str) -> list[str]:
    expected = list(STAGE_MODULES[stage])
    if stage == "P1" and not _content_classification_enabled(job_data):
        return [name for name in expected if name != "04-content-classifier"]
    return expected


def _effective_gate_for_run(job_data: JsonDict, gate: GateConfig) -> GateConfig:
    from movie_pipeline.jobctl.gate_loader import GateConfig as LoadedGateConfig
    from movie_pipeline.jobctl.constants import FILESYSTEM_SOURCE

    if gate.gate_id != "G-Analysis" or _content_classification_enabled(job_data):
        return gate

    legacy_source_keys = {
        key for key, src in gate.sources.items() if src.module == "04-content-classifier"
    }
    if not legacy_source_keys:
        return gate

    filtered_checks = [
        check
        for check in gate.checks
        if check.source not in legacy_source_keys
        and not (
            check.source == FILESYSTEM_SOURCE and check.path.startswith("04-content-classifier/")
        )
    ]
    filtered_sources = {
        key: src for key, src in gate.sources.items() if key not in legacy_source_keys
    }
    return LoadedGateConfig(
        gate_id=gate.gate_id,
        stage=gate.stage,
        gate_type=gate.gate_type,
        description=gate.description,
        sources=filtered_sources,
        checks=filtered_checks,
    )


def _load_gate_overrides_for_run(
    run_id: str, job_data: JsonDict, gate_id: str
) -> dict[str, JsonDict] | None:
    if not _content_classification_enabled(job_data):
        return None

    profile = load_content_profile(get_run_dir(run_id), job_data)
    if profile is None:
        return None
    gate_overrides = profile.get("gate_overrides")
    if not isinstance(gate_overrides, dict):
        return None
    selected = gate_overrides.get(gate_id)
    if not isinstance(selected, dict):
        return None
    return cast(dict[str, JsonDict], selected)


def _ensure_content_profile_ready(run_id: str, job_data: JsonDict, stage: str) -> None:
    if not _content_classification_enabled(job_data):
        return
    if stage in {"P0", "P1"}:
        return
    profile = load_content_profile(get_run_dir(run_id), job_data)
    if profile is None:
        raise ValueError(
            "content_profile is required for content classification enabled runs; "
            "run and merge 04-content-classifier first"
        )


def _check_preconditions(job_data: JsonDict, gate: GateConfig, stage: str, *, strict: bool) -> None:
    stages = cast(dict[str, JsonDict], job_data["stages"])
    stage_data = stages[stage]
    modules = cast(dict[str, JsonDict], stage_data["modules"])

    required_modules = _get_gate_required_modules(gate)
    for mod in required_modules:
        if mod in modules:
            if modules[mod]["status"] != "done":
                raise ValueError(f"Module {mod} not done (status: {modules[mod]['status']})")
        else:
            raise ValueError(f"Module {mod} not found in job, has it been executed?")

    stage_gates = STAGE_GATES[stage]
    gate_idx = stage_gates.index(gate.gate_id)
    if gate_idx > 0:
        existing_gates = get_stage_gate_results(stage_data)
        for prev_gate_id in stage_gates[:gate_idx]:
            if prev_gate_id not in existing_gates:
                raise ValueError(f"Prerequisite gate {prev_gate_id} not yet evaluated")
            prev_quality = cast(JsonDict, existing_gates[prev_gate_id].get("quality", {}))
            prev_status = str(prev_quality.get("status", ""))
            if prev_status == "hard_fail":
                raise ValueError(f"Prerequisite gate {prev_gate_id} is hard_fail, cannot proceed")
            if strict and prev_status != "pass":
                raise ValueError(
                    f"Prerequisite gate {prev_gate_id} is {prev_status}, strict checkpoint cannot proceed"
                )


def cmd_checkpoint(run_id: str, gate_id: str, strict: bool = False) -> int:
    from movie_pipeline.jobctl.evaluator import evaluate_gate
    from movie_pipeline.jobctl.gate_loader import load_gate

    gate = load_gate(gate_id)
    stage = gate.stage

    job_data = read_job(run_id)
    gate = _effective_gate_for_run(job_data, gate)
    _check_preconditions(job_data, gate, stage, strict=strict)
    _ensure_content_profile_ready(run_id, job_data, stage)

    artifacts_dir = get_artifacts_dir(run_id)
    overrides = _load_gate_overrides_for_run(run_id, job_data, gate_id)
    result = evaluate_gate(gate, artifacts_dir, overrides=overrides)

    stages = cast(dict[str, JsonDict], job_data["stages"])
    stage_data = stages[stage]
    _validate_stage_artifact_consistency(stage_data)

    if "gates" not in stage_data:
        stage_data["gates"] = cast(JsonDict, {})
    gates_map = cast(dict[str, JsonDict], stage_data["gates"])
    gates_map[gate_id] = _gate_result_to_dict(result)

    stage_gates = STAGE_GATES[stage]
    is_final_gate = gate_id == stage_gates[-1]

    if is_final_gate:
        all_gate_results = get_stage_gate_results(stage_data)
        has_hard_fail = any(
            cast(JsonDict, gr.get("quality", {})).get("status") == "hard_fail"
            for gr in all_gate_results.values()
        )
        has_non_pass = any(
            cast(JsonDict, gr.get("quality", {})).get("status") != "pass"
            for gr in all_gate_results.values()
        )
        if has_hard_fail or (strict and has_non_pass):
            stage_data["status"] = "failed"
        else:
            stage_data["status"] = "needs_review"
    elif result.status == "hard_fail" or (strict and result.status != "pass"):
        stage_data["status"] = "failed"

    job_data["updated_at"] = _utc_now_iso()
    write_job(run_id, job_data)

    append_event(
        run_id,
        {
            "event": "gate_evaluated",
            "run_id": run_id,
            "gate_id": gate_id,
            "stage": stage,
            "gate_type": result.gate_type,
            "status": result.status,
            "degraded": result.degraded,
            "failed_checks": cast(object, result.failed_checks),
            "warn_checks": cast(object, result.warn_checks),
        },
    )

    print(f"{gate_id}: {result.status.upper()} (stage={stage})")
    if result.failed_checks:
        print(f"  failed: {', '.join(result.failed_checks)}")
    if result.warn_checks:
        print(f"  warnings: {', '.join(result.warn_checks)}")

    if strict:
        return 0 if result.status == "pass" else 1
    return 1 if result.status == "hard_fail" else 0


def cmd_start_stage(run_id: str, stage: str) -> int:
    if stage not in STAGE_ORDER:
        raise ValueError(f"Invalid stage: {stage}")

    job_data = read_job(run_id)
    stages = cast(dict[str, JsonDict], job_data["stages"])
    stage_data = stages[stage]
    stage_data["status"] = "running"
    job_data["current_stage"] = stage
    job_data["updated_at"] = _utc_now_iso()
    write_job(run_id, job_data)

    append_event(
        run_id,
        {
            "event": "stage_start",
            "run_id": run_id,
            "stage": stage,
        },
    )
    print(f"Stage {stage} started for {run_id}")
    return 0


def cmd_approve(run_id: str, stage: str) -> int:
    if stage not in STAGE_ORDER:
        raise ValueError(f"Invalid stage: {stage}")

    job_data = read_job(run_id)
    stages = cast(dict[str, JsonDict], job_data["stages"])
    stage_data = stages[stage]
    current_status = str(stage_data["status"])

    if current_status != "needs_review":
        raise ValueError(f"Stage {stage} is not in needs_review state (current: {current_status})")

    gate_results = get_stage_gate_results(stage_data)
    if not gate_results:
        raise ValueError(f"Stage {stage} has no gate results, run checkpoint first")

    expected_gates = STAGE_GATES[stage]
    missing = [g for g in expected_gates if g not in gate_results]
    if missing:
        raise ValueError(f"Stage {stage} missing gate results: {missing}")

    stage_data["status"] = "approved"
    stage_data["approved_at"] = _utc_now_iso()
    job_data["updated_at"] = _utc_now_iso()
    write_job(run_id, job_data)

    append_event(
        run_id,
        {
            "event": "stage_approved",
            "run_id": run_id,
            "stage": stage,
            "by": "user",
        },
    )
    print(f"Stage {stage} approved for {run_id}")
    return 0


def cmd_resume(run_id: str, from_stage: str) -> int:
    if from_stage not in STAGE_ORDER:
        raise ValueError(f"Invalid stage: {from_stage}")

    job_data = read_job(run_id)
    stages = cast(dict[str, JsonDict], job_data["stages"])

    from_idx = STAGE_ORDER.index(from_stage)
    reset_stages: list[str] = []

    for stage_name in STAGE_ORDER[from_idx:]:
        stage_data = stages[stage_name]
        stage_data["status"] = "pending"

        modules = cast(dict[str, JsonDict], stage_data["modules"])
        for mod_data in modules.values():
            mod_data["attempt"] = _to_int(mod_data.get("attempt", 0), 0) + 1
            mod_data["status"] = "pending"

        # 清空 gates（新格式），同时删除旧 gate 单数字段防止 fallback 复活
        stage_data["gates"] = cast(JsonDict, {})
        stage_data.pop("gate", None)
        stage_data.pop("approved_at", None)

        reset_stages.append(stage_name)

    job_data["current_stage"] = from_stage
    job_data["updated_at"] = _utc_now_iso()
    write_job(run_id, job_data)

    append_event(
        run_id,
        {
            "event": "stage_resume",
            "run_id": run_id,
            "from_stage": from_stage,
            "reset_stages": cast(object, reset_stages),
        },
    )
    print(
        f"Resumed from {from_stage} for {run_id}, "
        f"stages {reset_stages[0]}..{reset_stages[-1]} reset to pending"
    )
    return 0
