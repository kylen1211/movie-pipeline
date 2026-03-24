# Author: Jimi
"""Stage 5 worker — LLM narrative labeling subprocess.

Reads sequence_index.json and keyframe paths, calls LLM in batches,
adds semantic narrative labels onto each sequence, and writes back
an enriched sequence_index.json.

Exit codes: 0 (success), 10 (retryable), 30 (unrecoverable).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] stage5 %(levelname)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("stage5_worker")

JsonDict = dict[str, object]

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_UNRECOVERABLE = 30

_MAX_RESPONSE_BYTES = 5 * 1024 * 1024

_EMOTION_ENUM = {
    "tension",
    "calm",
    "humor",
    "sadness",
    "awe",
    "climax",
    "fear",
    "anger",
    "surprise",
    "neutral",
}
_NARRATIVE_FUNCTION_ENUM = {"setup", "escalation", "climax", "resolution", "transition"}
_NARRATIVE_MODIFIER_ENUM = {
    "foreshadow",
    "reveal",
    "reversal",
    "sacrifice",
    "chase",
    "battle",
    "comic_relief",
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="stage5_worker")
    _ = p.add_argument("--sequence-index", required=True, help="Path to sequence_index.json")
    _ = p.add_argument("--keyframes-dir", required=True, help="Path to keyframes directory")
    _ = p.add_argument("--output-dir", required=True, help="Output directory")
    _ = p.add_argument("--source-hash", required=True)
    _ = p.add_argument("--params-hash", required=True)
    _ = p.add_argument("--model-id", default="default")
    _ = p.add_argument("--batch-size", type=int, default=15)
    return p


def _load_json(path: Path) -> JsonDict:
    with path.open("r", encoding="utf-8") as f:
        payload = cast(object, json.load(f))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return cast(JsonDict, payload)


def _write_json(path: Path, payload: JsonDict) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_tag_content(template: str, tag: str) -> str:
    pattern = re.compile(r"<" + re.escape(tag) + r">(.*?)</" + re.escape(tag) + r">", re.DOTALL)
    match = pattern.search(template)
    if match is None:
        return ""
    return match.group(1)


def _render_template(template: str, variables: dict[str, object]) -> str:
    pattern = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")

    def replacer(match: re.Match[str]) -> str:
        key = match.group(1)
        value = variables.get(key)
        if value is None:
            return ""
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)

    return pattern.sub(replacer, template)


def _render_prompt_messages(template_path: Path, variables: dict[str, object]) -> list[JsonDict]:
    template = template_path.read_text(encoding="utf-8")
    system_content = _extract_tag_content(template, "system")
    user_content = _extract_tag_content(template, "user")
    rendered_system = _render_template(system_content, variables)
    rendered_user = _render_template(user_content, variables)
    return [
        {"role": "system", "content": rendered_system.strip()},
        {"role": "user", "content": rendered_user.strip()},
    ]


def _validate_file_safety(path: Path, label: str) -> None:
    if path.is_symlink():
        raise RuntimeError(f"{label} must not be a symlink: {path}")
    if not path.is_file():
        raise RuntimeError(f"{label} file not found: {path}")
    file_size = path.stat().st_size
    if file_size > _MAX_RESPONSE_BYTES:
        raise RuntimeError(f"{label} exceeds 5 MB limit ({file_size} bytes): {path}")


def _load_and_validate_json(path: Path, label: str) -> JsonDict:
    with path.open("r", encoding="utf-8") as f:
        payload = cast(object, json.load(f))
    if not isinstance(payload, dict):
        raise RuntimeError(f"{label} must contain a JSON object")
    return cast(JsonDict, payload)


def _read_skill_response_file(src: Path, response_path: Path) -> JsonDict:
    if not src.is_absolute():
        raise RuntimeError(f"LLM_RESPONSE_FILE must be an absolute path, got: {src}")
    _validate_file_safety(src, "LLM_RESPONSE_FILE")
    shutil.copy2(src, response_path)
    payload = _load_and_validate_json(response_path, f"LLM_RESPONSE_FILE: {src}")
    raw_text = payload.get("raw_text")
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise RuntimeError(f"Skill response missing or empty 'raw_text' field: {src}")
    return payload


def _mock_response(batch_sequences: list[JsonDict]) -> JsonDict:
    labels: list[JsonDict] = []
    for seq in batch_sequences:
        seq_id = str(seq.get("id", ""))
        has_dialogue = bool(seq.get("has_dialogue", False))
        narrative_function = "transition"
        if seq_id.endswith(("1", "2", "3")):
            narrative_function = "setup"
        elif seq_id.endswith(("7", "8", "9")):
            narrative_function = "escalation"
        emotions = ["neutral"]
        if has_dialogue:
            emotions = ["calm"]
        labels.append(
            {
                "sequence_id": seq_id,
                "summary": f"Sequence {seq_id} shows a visual progression within the scene.",
                "characters": [],
                "emotion_tags": emotions,
                "narrative_function": narrative_function,
                "narrative_modifiers": [],
                "label_confidence": 0.72,
            }
        )
    return {
        "raw_text": json.dumps(labels, ensure_ascii=False),
        "model_id": "stage5-mock",
        "finish_reason": "mock",
        "timestamp": _now_iso(),
    }


def _read_skill_response_dir(response_dir: Path, batch_index: int, response_path: Path) -> JsonDict:
    batch_file = response_dir / f"batch_{batch_index:03d}.json"
    if not batch_file.exists():
        raise RuntimeError(
            f"LLM_RESPONSE_DIR missing batch file: {batch_file} (batch_index={batch_index})"
        )
    return _read_skill_response_file(batch_file, response_path)


def _call_llm(
    request_path: Path,
    response_path: Path,
    *,
    batch_sequences: list[JsonDict],
    batch_index: int = 0,
) -> JsonDict:
    if os.getenv("LLM_MOCK", "").strip().lower() == "true":
        response = _mock_response(batch_sequences)
        _write_json(response_path, response)
        return response

    response_dir = os.getenv("LLM_RESPONSE_DIR", "").strip()
    if response_dir:
        return _read_skill_response_dir(Path(response_dir), batch_index, response_path)

    response_file = os.getenv("LLM_RESPONSE_FILE", "").strip()
    if response_file:
        return _read_skill_response_file(Path(response_file), response_path)

    callback = os.getenv("LLM_CALLBACK", "").strip()
    if not callback:
        raise RuntimeError(
            "No LLM source available. Set one of: "
            "LLM_MOCK=true, LLM_RESPONSE_DIR=<dir>, "
            "LLM_RESPONSE_FILE=<path>, or LLM_CALLBACK=<executable>"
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


def _parse_label_payload(response_payload: JsonDict) -> list[JsonDict]:
    raw = response_payload.get("raw_text")
    parsed: object
    if isinstance(raw, str):
        parsed = json.loads(raw)
    else:
        parsed = response_payload.get("labels", response_payload)

    if isinstance(parsed, dict):
        if isinstance(parsed.get("labels"), list):
            parsed = parsed.get("labels")
        elif isinstance(parsed.get("sequences"), list):
            parsed = parsed.get("sequences")

    if not isinstance(parsed, list):
        raise ValueError("Stage5 LLM output must be a JSON array")
    return [cast(JsonDict, item) for item in parsed if isinstance(item, dict)]


def _sanitize_list_of_str(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text:
            continue
        if text not in result:
            result.append(text)
    return result


def _clamp_conf(value: object) -> float:
    if isinstance(value, bool):
        return 0.0
    if not isinstance(value, (int, float, str)):
        return 0.0
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, round(num, 3)))


def _default_label() -> JsonDict:
    return {
        "summary": "",
        "characters": [],
        "emotion_tags": [],
        "narrative_function": "",
        "narrative_modifiers": [],
        "label_confidence": 0.0,
    }


def _normalize_label(item: JsonDict) -> JsonDict:
    summary_raw = item.get("summary")
    summary = summary_raw.strip() if isinstance(summary_raw, str) else ""

    characters = _sanitize_list_of_str(item.get("characters"))
    emotion_tags = [
        tag for tag in _sanitize_list_of_str(item.get("emotion_tags")) if tag in _EMOTION_ENUM
    ]

    narrative_function_raw = item.get("narrative_function")
    narrative_function = (
        narrative_function_raw
        if isinstance(narrative_function_raw, str)
        and narrative_function_raw in _NARRATIVE_FUNCTION_ENUM
        else ""
    )

    narrative_modifiers = [
        m
        for m in _sanitize_list_of_str(item.get("narrative_modifiers"))
        if m in _NARRATIVE_MODIFIER_ENUM
    ]

    return {
        "summary": summary,
        "characters": characters,
        "emotion_tags": emotion_tags,
        "narrative_function": narrative_function,
        "narrative_modifiers": narrative_modifiers,
        "label_confidence": _clamp_conf(item.get("label_confidence")),
    }


def _build_batch_sequences(
    sequences: list[JsonDict],
    *,
    keyframes_dir: Path,
) -> list[JsonDict]:
    batch_payload: list[JsonDict] = []
    for seq in sequences:
        shot_ids_value = seq.get("shot_ids")
        shot_ids = (
            [s for s in shot_ids_value if isinstance(s, str)]
            if isinstance(shot_ids_value, list)
            else []
        )
        keyframe_paths = [str((keyframes_dir / f"{sid}.jpg").resolve()) for sid in shot_ids]
        batch_payload.append(
            {
                "id": seq.get("id", ""),
                "start_sec": seq.get("start_sec"),
                "end_sec": seq.get("end_sec"),
                "shot_ids": shot_ids,
                "keyframe_paths": keyframe_paths,
                "dialogue_summary": seq.get("dialogue_summary", ""),
                "has_dialogue": bool(seq.get("has_dialogue", False)),
            }
        )
    return batch_payload


def _chunked(items: list[JsonDict], size: int) -> list[list[JsonDict]]:
    if size <= 0:
        size = 15
    return [items[i : i + size] for i in range(0, len(items), size)]


def _build_request_payload(
    *,
    model_id: str,
    messages: list[JsonDict],
    variables: JsonDict,
    batch_index: int,
) -> JsonDict:
    return {
        "timestamp": _now_iso(),
        "model_id": model_id,
        "messages": messages,
        "sampling_params": {"temperature": 0.2, "max_tokens": 2500, "stop": None},
        "prompt_template": "stage5_label.md",
        "variables": variables,
        "batch_index": batch_index,
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    sequence_index_path = Path(args.sequence_index)
    keyframes_dir = Path(args.keyframes_dir)
    output_dir = Path(args.output_dir)

    if not sequence_index_path.exists():
        logger.error("sequence_index.json not found: %s", sequence_index_path)
        return EXIT_UNRECOVERABLE

    if not keyframes_dir.exists() or not keyframes_dir.is_dir():
        logger.error("keyframes directory not found: %s", keyframes_dir)
        return EXIT_UNRECOVERABLE

    try:
        sequence_index = _load_json(sequence_index_path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        logger.error("Failed to parse sequence_index.json: %s", exc)
        return EXIT_UNRECOVERABLE

    sequences = sequence_index.get("sequences", [])
    if not isinstance(sequences, list):
        logger.error("sequence_index.sequences is not a list")
        return EXIT_UNRECOVERABLE

    project_root = Path(__file__).resolve().parents[3]
    prompt_path = project_root / "prompts" / "03-note-taking" / "stage5_label.md"
    schema_path = project_root / "prompts" / "03-note-taking" / "output.schema.json"

    try:
        prompt_template = prompt_path.read_text(encoding="utf-8")
        output_schema = schema_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.error("Failed to read stage5 prompt/schema: %s", exc)
        return EXIT_UNRECOVERABLE

    if "<system>" not in prompt_template or "<user>" not in prompt_template:
        logger.error("Invalid prompt template format: missing <system>/<user> tags")
        return EXIT_UNRECOVERABLE

    batch_size = max(1, int(args.batch_size))
    batches = _chunked(
        [cast(JsonDict, item) for item in sequences if isinstance(item, dict)], batch_size
    )

    llm_calls = 0
    fallback_count = 0
    previous_labels_context: list[JsonDict] = []

    for batch_idx, batch_sequences in enumerate(batches):
        llm_batch_dir = output_dir / "llm" / "stage5" / f"batch_{batch_idx:03d}"
        llm_batch_dir.mkdir(parents=True, exist_ok=True)

        batch_payload = _build_batch_sequences(batch_sequences, keyframes_dir=keyframes_dir)
        variables: JsonDict = {
            "batch_index": batch_idx,
            "output_schema": output_schema,
            "batch_sequences_json": json.dumps(batch_payload, ensure_ascii=False, indent=2),
            "previous_labels_json": json.dumps(
                previous_labels_context, ensure_ascii=False, indent=2
            ),
        }

        messages = _render_prompt_messages(prompt_path, variables)
        request_payload = _build_request_payload(
            model_id=str(args.model_id),
            messages=messages,
            variables=variables,
            batch_index=batch_idx,
        )

        request_path = llm_batch_dir / "request.json"
        response_path = llm_batch_dir / "response.json"
        parsed_path = llm_batch_dir / "parsed.json"

        try:
            _write_json(request_path, request_payload)
            llm_calls += 1
            response_payload = _call_llm(
                request_path,
                response_path,
                batch_sequences=batch_sequences,
                batch_index=batch_idx,
            )
            labels = _parse_label_payload(response_payload)
            parsed_obj: JsonDict = {"labels": labels}
            _write_json(parsed_path, parsed_obj)

            labels_by_sequence_id: dict[str, JsonDict] = {}
            for label in labels:
                seq_id = label.get("sequence_id")
                if isinstance(seq_id, str) and seq_id:
                    labels_by_sequence_id[seq_id] = _normalize_label(label)

            for seq in batch_sequences:
                seq_id = seq.get("id")
                seq_label = _default_label()
                if isinstance(seq_id, str) and seq_id in labels_by_sequence_id:
                    seq_label = labels_by_sequence_id[seq_id]
                for key, value in seq_label.items():
                    seq[key] = value
                seq["label_source"] = "llm"
        except Exception as exc:
            logger.warning(
                "Stage5 batch %03d labeling failed, fallback applied: %s", batch_idx, exc
            )
            fallback_count += len(batch_sequences)
            for seq in batch_sequences:
                for key, value in _default_label().items():
                    seq[key] = value
                seq["label_source"] = "fallback"
            try:
                _write_json(parsed_path, {"labels": [], "error": str(exc)})
            except OSError:
                logger.warning(
                    "Failed to persist parsed fallback artifact for batch %03d", batch_idx
                )

        batch_context: list[JsonDict] = []
        for seq in batch_sequences:
            batch_context.append(
                {
                    "sequence_id": seq.get("id", ""),
                    "narrative_function": seq.get("narrative_function", ""),
                    "emotion_tags": seq.get("emotion_tags", []),
                    "summary": seq.get("summary", ""),
                }
            )
        previous_labels_context = batch_context

    sequence_index["sequences"] = sequences
    sequence_index["stage5_params_hash"] = str(args.params_hash)
    sequence_index["stage5_model_id"] = str(args.model_id)
    sequence_index["stage5_batch_size"] = batch_size
    sequence_index["stage5_stats"] = {
        "llm_calls": llm_calls,
        "fallback_count": fallback_count,
        "total_sequences": len(sequences),
    }

    output_path = output_dir / "sequence_index.json"
    try:
        _write_json(output_path, sequence_index)
    except OSError as exc:
        logger.error("Failed to write sequence_index.json: %s", exc)
        return EXIT_RETRYABLE

    logger.info(
        "Stage 5 complete: labeled=%d fallback=%d llm_calls=%d",
        len(sequences) - fallback_count,
        fallback_count,
        llm_calls,
    )
    return EXIT_SUCCESS


if __name__ == "__main__":
    raise SystemExit(main())
