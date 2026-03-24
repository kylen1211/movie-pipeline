from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from movie_pipeline.core.result import read_result

JsonDict = dict[str, object]

_FALLBACK_PARAMS: dict[str, Any] = {
    "compression_ratio": {"min": 0.30, "max": 0.50},
    "voiceover_coverage": {"min": 0.40, "max": 0.60},
    "max_subtitle_cps": 22,
    "cuts_per_min": {"min": 5, "max": 10},
}


def find_output_by_role(result_data: JsonDict, *, role: str) -> str | None:
    outputs = result_data.get("outputs")
    if not isinstance(outputs, list):
        return None
    for item in outputs:
        if not isinstance(item, dict):
            continue
        if item.get("role") == role and isinstance(item.get("path"), str):
            return cast(str, item["path"])
    return None


def load_content_profile(run_dir: Path, job_data: JsonDict) -> dict[str, Any] | None:
    p1_modules = _stage_modules(job_data, stage="P1")
    module_04 = p1_modules.get("04-content-classifier")
    if not isinstance(module_04, dict) or module_04.get("status") != "done":
        return None

    result_path = module_04.get("result_path")
    if not isinstance(result_path, str):
        return None

    result_abs = run_dir / result_path
    if not result_abs.exists():
        return None

    result_data = read_result(result_abs)
    profile_rel = find_output_by_role(result_data, role="content_profile")
    if profile_rel is None:
        return None

    profile_abs = result_abs.parent / profile_rel
    if not profile_abs.exists():
        return None

    import json

    with profile_abs.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        return None
    return cast(dict[str, Any], data)


def get_param(run_dir: Path, job_data: JsonDict, key: str) -> Any:
    profile = load_content_profile(run_dir, job_data)
    if profile is not None:
        params = profile.get("parameters", {})
        if isinstance(params, dict) and key in params:
            return params[key]
    return _FALLBACK_PARAMS.get(key)


def _stage_modules(job_data: JsonDict, *, stage: str) -> dict[str, JsonDict]:
    stages = job_data.get("stages")
    if not isinstance(stages, dict):
        return {}
    stage_data = stages.get(stage)
    if not isinstance(stage_data, dict):
        return {}
    modules = stage_data.get("modules")
    if not isinstance(modules, dict):
        return {}
    return cast(dict[str, JsonDict], modules)
