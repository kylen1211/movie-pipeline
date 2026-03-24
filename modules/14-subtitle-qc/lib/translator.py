from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import cast

# Author: Jimi

JsonDict = dict[str, object]
logger = logging.getLogger(__name__)

_MAX_RESPONSE_BYTES = 5 * 1024 * 1024


class TranslationError(RuntimeError):
    retryable: bool

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


def translate_entries(
    entries: list[JsonDict],
    *,
    source_language: str,
    target_language: str,
    work_dir: Path,
) -> list[JsonDict]:
    request_payload: JsonDict = {
        "task": "subtitle_translation",
        "source_language": source_language,
        "target_language": target_language,
        "entries": [
            {
                "index": _as_int(e.get("index"), default=idx + 1),
                "text": _as_str(e.get("text"), default=""),
            }
            for idx, e in enumerate(entries)
        ],
        "constraints": {
            "preserve_index_order": True,
            "one_to_one_mapping": True,
        },
    }

    work_dir.mkdir(parents=True, exist_ok=True)
    request_path = work_dir / "translate-request.json"
    response_path = work_dir / "translate-response.json"
    _write_json(request_path, request_payload)

    response = _call_llm(request_path, response_path, target_language=target_language)

    translations_raw = response.get("translations")
    if not isinstance(translations_raw, list):
        raise TranslationError("LLM response missing 'translations' array")

    translations = cast(list[object], translations_raw)
    result: list[JsonDict] = []
    for item in translations:
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))

    _validate_translation_structure(result)
    return result


def _validate_translation_structure(translations: list[JsonDict]) -> None:
    seen_indices: set[int] = set()
    for i, t in enumerate(translations):
        idx = t.get("index")
        if not isinstance(idx, (int, float)):
            raise TranslationError(
                f"Translation entry #{i}: missing or invalid 'index' field",
                retryable=False,
            )
        text = t.get("text")
        if not isinstance(text, str):
            raise TranslationError(
                f"Translation entry #{i}: missing or invalid 'text' field",
                retryable=False,
            )
        int_idx = int(idx)
        if int_idx in seen_indices:
            raise TranslationError(
                f"Duplicate translation index: {int_idx}",
                retryable=False,
            )
        seen_indices.add(int_idx)


def _call_llm(request_path: Path, response_path: Path, *, target_language: str) -> JsonDict:
    if os.getenv("LLM_MOCK", "").strip().lower() == "true":
        response = _mock_response(request_path, target_language=target_language)
        _write_json(response_path, response)
        return response

    response_file = os.getenv("LLM_RESPONSE_FILE", "").strip()
    if response_file:
        return _read_response_file(Path(response_file), response_path)

    response_dir = os.getenv("LLM_RESPONSE_DIR", "").strip()
    if response_dir:
        translate_file = Path(response_dir) / "translate-response.json"
        if translate_file.is_file():
            return _read_response_file(translate_file, response_path)

    callback = os.getenv("LLM_CALLBACK", "").strip()
    if not callback:
        raise TranslationError(
            "No LLM source available. Set one of: LLM_MOCK=true, LLM_RESPONSE_FILE=<path>, LLM_RESPONSE_DIR=<path>, or LLM_CALLBACK=<executable>",
            retryable=False,
        )

    completed = subprocess.run(
        [callback, "--request", str(request_path), "--output", str(response_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        stderr = completed.stderr.strip() or completed.stdout.strip() or "unknown"
        raise TranslationError(f"LLM callback failed: {stderr}", retryable=True)

    return _load_json(response_path, "LLM callback response")


def _mock_response(request_path: Path, *, target_language: str) -> JsonDict:
    request_data = _load_json(request_path, "translate request")
    entries_raw = request_data.get("entries")
    if not isinstance(entries_raw, list):
        return {"translations": []}

    tag = target_language.upper()
    translations: list[JsonDict] = []
    for item in cast(list[object], entries_raw):
        if not isinstance(item, dict):
            continue
        entry = cast(JsonDict, item)
        idx = _as_int(entry.get("index"), default=0)
        text = _as_str(entry.get("text"), default="")
        translations.append({"index": idx, "text": f"[{tag}] {text}"})
    return {"translations": translations}


def _read_response_file(src: Path, response_path: Path) -> JsonDict:
    if not src.is_absolute():
        raise TranslationError(f"Response file must be an absolute path, got: {src}")
    if src.is_symlink():
        raise TranslationError(f"Response file must not be a symlink: {src}")
    if not src.is_file():
        raise TranslationError(f"Response file not found: {src}")
    file_size = src.stat().st_size
    if file_size > _MAX_RESPONSE_BYTES:
        raise TranslationError(f"Response file exceeds 5 MB limit ({file_size} bytes): {src}")
    _ = shutil.copy2(src, response_path)
    return _load_json(response_path, f"response file: {src}")


def _load_json(path: Path, label: str) -> JsonDict:
    try:
        with path.open("r", encoding="utf-8") as f:
            payload = cast(object, json.load(f))
    except (OSError, json.JSONDecodeError) as exc:
        raise TranslationError(f"Failed to read {label}: {exc}") from exc
    if not isinstance(payload, dict):
        raise TranslationError(f"{label} must contain a JSON object")
    return cast(JsonDict, payload)


def _write_json(path: Path, payload: JsonDict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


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


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default
