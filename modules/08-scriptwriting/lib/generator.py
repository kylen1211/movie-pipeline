from __future__ import annotations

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
logger = logging.getLogger(__name__)

# Author: Jimi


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


_MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # Author: Jimi


def call_llm(request_path: Path, response_path: Path) -> JsonDict:
    """Call LLM with priority: LLM_MOCK > LLM_RESPONSE_FILE > LLM_RESPONSE_DIR > LLM_CALLBACK.

    LLM_RESPONSE_FILE: Skill pre-generated single response (absolute path).
    LLM_RESPONSE_DIR: Skill pre-generated per-segment responses (absolute dir path).
    """
    # Priority 1: Mock mode (fixtures)
    if os.getenv("LLM_MOCK", "").strip().lower() == "true":
        response = _mock_response(request_path)
        _write_json(response_path, response)
        return response

    # Priority 2: Skill pre-generated single response
    response_file = os.getenv("LLM_RESPONSE_FILE", "").strip()
    if response_file:
        return _read_skill_response_file(Path(response_file), response_path)

    # Priority 3: Skill pre-generated per-segment responses
    response_dir = os.getenv("LLM_RESPONSE_DIR", "").strip()
    if response_dir:
        return _read_skill_response_dir(Path(response_dir), request_path, response_path)

    # Priority 4: External callback
    callback = os.getenv("LLM_CALLBACK", "").strip()
    if not callback:
        raise RuntimeError(
            "No LLM source available. Set one of: "
            "LLM_MOCK=true, LLM_RESPONSE_FILE=<path>, "
            "LLM_RESPONSE_DIR=<path>, or LLM_CALLBACK=<executable>"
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


def _read_skill_response_file(src: Path, response_path: Path) -> JsonDict:
    if not src.is_absolute():
        raise RuntimeError(f"LLM_RESPONSE_FILE must be an absolute path, got: {src}")
    _validate_file_safety(src, "LLM_RESPONSE_FILE")
    logger.info("Using Skill pre-generated response (FILE): %s", src)
    shutil.copy2(src, response_path)
    payload = _load_and_validate_json(response_path, f"LLM_RESPONSE_FILE: {src}")
    _validate_raw_text(payload, str(src))
    return payload


def _read_skill_response_dir(dir_path: Path, request_path: Path, response_path: Path) -> JsonDict:
    if not dir_path.is_absolute():
        raise RuntimeError(f"LLM_RESPONSE_DIR must be an absolute path, got: {dir_path}")
    if dir_path.is_symlink():
        raise RuntimeError(f"LLM_RESPONSE_DIR must not be a symlink: {dir_path}")
    if not dir_path.is_dir():
        raise RuntimeError(f"LLM_RESPONSE_DIR is not a directory: {dir_path}")

    seg_index = _extract_segment_index(request_path)
    seg_file = dir_path / f"seg_{seg_index:03d}.json"
    _validate_file_safety(seg_file, f"LLM_RESPONSE_DIR segment {seg_file.name}")
    logger.info("Using Skill pre-generated response (DIR): %s", seg_file)
    shutil.copy2(seg_file, response_path)
    payload = _load_and_validate_json(response_path, f"LLM_RESPONSE_DIR segment: {seg_file}")
    _validate_raw_text(payload, str(seg_file))
    return payload


def _validate_file_safety(path: Path, label: str) -> None:
    if path.is_symlink():
        raise RuntimeError(f"{label} must not be a symlink: {path}")
    if not path.is_file():
        raise RuntimeError(f"{label} file not found: {path}")
    file_size = path.stat().st_size
    if file_size > _MAX_RESPONSE_BYTES:
        raise RuntimeError(f"{label} exceeds 5 MB limit ({file_size} bytes): {path}")


def _load_and_validate_json(path: Path, label: str) -> JsonDict:
    try:
        with path.open("r", encoding="utf-8") as f:
            payload = cast(object, json.load(f))
    except (OSError, json.JSONDecodeError):
        logger.exception("Failed to read %s", label)
        raise RuntimeError(f"{label} is not valid JSON")
    if not isinstance(payload, dict):
        raise RuntimeError(f"{label} must contain a JSON object")
    return cast(JsonDict, payload)


def _validate_raw_text(payload: JsonDict, label: str) -> None:
    raw_text = payload.get("raw_text")
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise RuntimeError(f"Skill response missing or empty 'raw_text' field: {label}")


def _extract_segment_index(request_path: Path) -> int:
    try:
        with request_path.open("r", encoding="utf-8") as f:
            req_data = cast(object, json.load(f))
    except (OSError, json.JSONDecodeError):
        logger.exception("Failed to read request payload: %s", request_path)
        raise RuntimeError(f"request_path is not valid JSON: {request_path}")

    if not isinstance(req_data, dict):
        return 0
    variables = cast(dict[str, object], req_data).get("variables")
    if not isinstance(variables, dict):
        return 0
    raw_idx = cast(dict[str, object], variables).get("segment_index")
    if isinstance(raw_idx, int):
        return raw_idx
    if isinstance(raw_idx, str):
        try:
            return int(raw_idx)
        except ValueError:
            return 0
    return 0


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
    raw = "|".join([inputs_hash, prompt_hash, output_schema_hash, model_id, params_hash])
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

    pattern = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")

    def replacer(match: re.Match[str]) -> str:
        key = match.group(1)
        value = variables.get(key)
        if value is None:
            return ""
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)

    return pattern.sub(replacer, content)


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
    if isinstance(value, tuple):
        return len(cast(tuple[object, ...], value)) > 0
    if isinstance(value, set):
        return len(cast(set[object], value)) > 0
    if isinstance(value, bool):
        return value
    return True


def _mock_response(request_path: Path) -> JsonDict:
    fixture_dir = PROJECT_ROOT / "prompts" / "08-scriptwriting" / "fixtures"
    with request_path.open("r", encoding="utf-8") as f:
        request_data = cast(object, json.load(f))
    if not isinstance(request_data, dict):
        raise RuntimeError("request.json must be object")
    request_dict = cast(dict[str, object], request_data)

    variables = request_dict.get("variables")
    segment_index = 0
    is_zh = False
    if isinstance(variables, dict):
        raw_index = cast(dict[str, object], variables).get("segment_index")
        if isinstance(raw_index, int):
            segment_index = raw_index
        elif isinstance(raw_index, str):
            try:
                segment_index = int(raw_index)
            except ValueError:
                segment_index = 0
        lang_full = str(cast(dict[str, object], variables).get("language_full_name", ""))
        is_zh = lang_full.lower() in ("chinese", "中文")

    lang_suffix = "_zh" if is_zh else ""

    if segment_index == 0:
        fixture_path = fixture_dir / f"mock_response_good{lang_suffix}.json"
        with fixture_path.open("r", encoding="utf-8") as f:
            data = cast(object, json.load(f))
        return cast(JsonDict, data)

    fixture_path = fixture_dir / f"example_output{lang_suffix}.json"
    with fixture_path.open("r", encoding="utf-8") as f:
        segment_data = cast(object, json.load(f))
    if not isinstance(segment_data, dict):
        raise RuntimeError(f"example_output{lang_suffix}.json must be object")

    base_text = str(cast(dict[str, object], segment_data).get("text", ""))
    if is_zh:
        import re

        text = base_text + f" 第{segment_index}段。"
        cjk_count = len(re.findall(r"[\u4e00-\u9fff\u3400-\u4dbf]", text))
        segment_data["text"] = text
        segment_data["word_count"] = cjk_count
    else:
        text = base_text + " Segment " + str(segment_index) + "."
        segment_data["text"] = text
        segment_data["word_count"] = len(text.split())

    raw_text = json.dumps(segment_data, ensure_ascii=False)
    return {
        "model_id": "mock-model-v1",
        "raw_text": raw_text,
        "usage": {
            "input_tokens": 1200 + segment_index * 10,
            "output_tokens": 700 + segment_index * 8,
        },
        "finish_reason": "end_turn",
        "timestamp": _now_iso(),
    }


def _write_json(path: Path, payload: JsonDict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
