from __future__ import annotations

# Author: Jimi

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from movie_pipeline.core.paths import PROJECT_ROOT

JsonDict = dict[str, object]

MODULE_NAME = "06-beat-structure"

_log = logging.getLogger(MODULE_NAME)


def render_prompt(template_path: Path, variables: dict[str, object]) -> list[JsonDict]:
    template = template_path.read_text(encoding="utf-8")
    system_content = _extract_tag_content(template, "system")
    user_content = _extract_tag_content(template, "user")

    rendered_system = _render_template(system_content, variables)
    rendered_user = _render_template(user_content, variables)

    return [
        {"role": "system", "content": rendered_system.strip()},
        {"role": "user", "content": rendered_user.strip()},
    ]


def call_llm(request_path: Path, response_path: Path) -> JsonDict:
    """Call LLM with priority: LLM_MOCK > LLM_RESPONSE_FILE > LLM_CALLBACK.

    LLM_RESPONSE_FILE: Skill pre-generated response (absolute path).
    When set, module reads the response directly without external API calls.
    """
    # Priority 1: Mock mode (fixtures)
    if os.getenv("LLM_MOCK", "").strip().lower() == "true":
        response = _mock_response()
        _write_json(response_path, response)
        return response

    # Priority 2: Skill pre-generated response
    response_file = os.getenv("LLM_RESPONSE_FILE", "").strip()
    if response_file:
        return _read_skill_response(Path(response_file), response_path)

    # Priority 3: External callback
    callback = os.getenv("LLM_CALLBACK", "").strip()
    if not callback:
        raise RuntimeError(
            "No LLM source available. Set one of: "
            "LLM_MOCK=true, LLM_RESPONSE_FILE=<path>, or LLM_CALLBACK=<executable>"
        )

    completed = subprocess.run(
        [callback, "--request", str(request_path), "--output", str(response_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            "LLM callback failed: "
            + (completed.stderr.strip() or completed.stdout.strip() or "unknown")
        )

    with response_path.open("r", encoding="utf-8") as f:
        payload = cast(object, json.load(f))
    if not isinstance(payload, dict):
        raise RuntimeError("LLM callback response must be a JSON object")
    return cast(JsonDict, payload)


def _read_skill_response(src: Path, response_path: Path) -> JsonDict:
    if not src.exists():
        raise RuntimeError(f"LLM_RESPONSE_FILE set but file not found: {src}")
    if not src.is_absolute():
        raise RuntimeError(f"LLM_RESPONSE_FILE must be an absolute path, got: {src}")
    if src.is_symlink():
        raise RuntimeError(f"LLM_RESPONSE_FILE must not be a symlink: {src}")
    if not src.is_file():
        raise RuntimeError(f"LLM_RESPONSE_FILE must be a regular file: {src}")
    _MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MB
    file_size = src.stat().st_size
    if file_size > _MAX_RESPONSE_BYTES:
        raise RuntimeError(f"LLM_RESPONSE_FILE exceeds 5 MB limit ({file_size} bytes): {src}")
    _log.info("Using Skill pre-generated response: %s", src)
    shutil.copy2(src, response_path)
    with response_path.open("r", encoding="utf-8") as f:
        payload = cast(object, json.load(f))
    if not isinstance(payload, dict):
        raise RuntimeError(f"Skill response is not a JSON object: {src}")
    raw_text = cast(dict[str, object], payload).get("raw_text")
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise RuntimeError(f"Skill response missing or empty 'raw_text' field: {src}")
    return cast(JsonDict, payload)


def parse_llm_output(raw_text: str) -> JsonDict | None:
    try:
        parsed = cast(object, json.loads(raw_text))
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    return cast(JsonDict, parsed)


def build_request_payload(
    *,
    model_id: str,
    messages: list[JsonDict],
    temperature: float,
    max_tokens: int,
    prompt_hash: str,
    output_schema_hash: str,
    variables: JsonDict,
    params_hash: str,
    inputs_hash: str,
) -> JsonDict:
    cache_key = compute_cache_key(
        inputs_hash=inputs_hash,
        prompt_hash=prompt_hash,
        output_schema_hash=output_schema_hash,
        model_id=model_id,
        params_hash=params_hash,
    )
    return {
        "timestamp": _now_iso(),
        "model_id": model_id,
        "messages": messages,
        "sampling_params": {"temperature": temperature, "max_tokens": max_tokens, "stop": None},
        "prompt_template": "prompt.md",
        "prompt_hash": prompt_hash,
        "output_schema_hash": output_schema_hash,
        "variables": variables,
        "cache_key": cache_key,
    }


def compute_cache_key(
    *,
    inputs_hash: str,
    prompt_hash: str,
    output_schema_hash: str,
    model_id: str,
    params_hash: str,
) -> str:
    """cache_key = sha256(inputs_hash|prompt_hash|output_schema_hash|model_id|params_hash)."""
    raw = "|".join([inputs_hash, prompt_hash, output_schema_hash, model_id, params_hash])
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def compute_params_hash(params: JsonDict) -> str:
    keys = [
        "target_duration_sec",
        "words_per_sec",
        "temperature",
        "max_tokens",
        "language",
    ]
    subset: dict[str, object] = {}
    for k in keys:
        v = params.get(k)
        if v is not None:
            subset[k] = v
    raw = json.dumps(subset, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _extract_tag_content(template: str, tag: str) -> str:
    pattern = re.compile(r"<" + re.escape(tag) + r">(.*?)</" + re.escape(tag) + r">", re.DOTALL)
    match = pattern.search(template)
    if match is None:
        return ""
    return match.group(1)


def _render_template(template: str, variables: dict[str, object]) -> str:
    content = _render_conditionals(template, variables)
    pattern = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")

    def replacer(match: re.Match[str]) -> str:
        key = match.group(1)
        value = _resolve_dotted(variables, key)
        if value is None:
            return ""
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)

    return pattern.sub(replacer, content)


def _resolve_dotted(variables: dict[str, object], key: str) -> object:
    """Resolve dotted keys like 'narrative_constraints_summary.template_id'."""
    if "." not in key:
        return variables.get(key)
    parts = key.split(".", 1)
    parent = variables.get(parts[0])
    if isinstance(parent, dict):
        return cast(dict[str, object], parent).get(parts[1])
    return variables.get(key)


def _render_conditionals(template: str, variables: dict[str, object]) -> str:
    pattern = re.compile(
        r"\{\{#if\s+([a-zA-Z0-9_]+)\s*\}\}(.*?)\{\{/if\}\}",
        re.DOTALL,
    )
    content = template
    while True:
        match = pattern.search(content)
        if match is None:
            break
        var_name = match.group(1)
        block = match.group(2)
        value = variables.get(var_name)
        replacement = block if _is_truthy(value) else ""
        content = content[: match.start()] + replacement + content[match.end() :]
    return content


def _is_truthy(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return len(cast(list[object], value)) > 0
    if isinstance(value, dict):
        return len(cast(dict[object, object], value)) > 0
    if isinstance(value, bool):
        return value
    return True


def _mock_response() -> JsonDict:
    fixture_dir = PROJECT_ROOT / "prompts" / MODULE_NAME / "fixtures"
    fixture_path = fixture_dir / "mock_response_good.json"
    with fixture_path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    return cast(JsonDict, data)


def _write_json(path: Path, payload: JsonDict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
