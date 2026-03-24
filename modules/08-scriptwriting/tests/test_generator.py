from __future__ import annotations

# Author: Jimi

import json
import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

import pytest

_ = sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

generator = import_module("lib.generator")
call_llm = cast(Callable[[Path, Path], dict[str, object]], generator.call_llm)


def _write_request(path: Path, segment_index: int) -> None:
    payload = {"variables": {"segment_index": segment_index}}
    _ = path.write_text(json.dumps(payload), encoding="utf-8")


def _clear_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_MOCK", raising=False)
    monkeypatch.delenv("LLM_RESPONSE_FILE", raising=False)
    monkeypatch.delenv("LLM_RESPONSE_DIR", raising=False)
    monkeypatch.delenv("LLM_CALLBACK", raising=False)


def test_priority_chain_mock_takes_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    _write_request(request_path, segment_index=0)

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_MOCK", "true")
    monkeypatch.setenv("LLM_RESPONSE_FILE", str(tmp_path / "not_exist.json"))
    monkeypatch.setenv("LLM_RESPONSE_DIR", str(tmp_path / "not_exist_dir"))

    result = call_llm(request_path, response_path)

    assert isinstance(result, dict)
    assert response_path.is_file()
    persisted = cast(object, json.loads(response_path.read_text(encoding="utf-8")))
    assert isinstance(persisted, dict)


def test_response_file_reads_json_object(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    fixture_path = tmp_path / "llm_response.json"
    _write_request(request_path, segment_index=0)

    expected = {"raw_text": '{"ok":true}', "model_id": "fixture-model"}
    _ = fixture_path.write_text(json.dumps(expected), encoding="utf-8")

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_FILE", str(fixture_path))

    result = call_llm(request_path, response_path)

    assert result == expected
    assert json.loads(response_path.read_text(encoding="utf-8")) == expected


def test_response_dir_reads_requested_segment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    responses_dir = tmp_path / "responses"
    responses_dir.mkdir()
    _write_request(request_path, segment_index=1)

    _ = (responses_dir / "seg_000.json").write_text(
        json.dumps({"raw_text": '{"text":"segment zero"}', "model_id": "m"}), encoding="utf-8"
    )
    _ = (responses_dir / "seg_001.json").write_text(
        json.dumps({"raw_text": '{"text":"segment one"}', "model_id": "m"}), encoding="utf-8"
    )
    _ = (responses_dir / "seg_002.json").write_text(
        json.dumps({"raw_text": '{"text":"segment two"}', "model_id": "m"}), encoding="utf-8"
    )

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_DIR", str(responses_dir))

    result = call_llm(request_path, response_path)

    assert result["raw_text"] == '{"text":"segment one"}'


def test_response_dir_missing_segment_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    responses_dir = tmp_path / "responses"
    responses_dir.mkdir()
    _write_request(request_path, segment_index=5)

    _ = (responses_dir / "seg_000.json").write_text(
        json.dumps({"text": "only zero"}), encoding="utf-8"
    )

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_DIR", str(responses_dir))

    with pytest.raises(RuntimeError, match="file not found"):
        _ = call_llm(request_path, response_path)


def test_response_dir_bad_json_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    responses_dir = tmp_path / "responses"
    responses_dir.mkdir()
    _write_request(request_path, segment_index=1)

    _ = (responses_dir / "seg_001.json").write_text("{bad-json", encoding="utf-8")

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_DIR", str(responses_dir))

    with pytest.raises(RuntimeError, match="not valid JSON"):
        _ = call_llm(request_path, response_path)


def test_response_file_symlink_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    target_path = tmp_path / "target.json"
    symlink_path = tmp_path / "symlink.json"
    _write_request(request_path, segment_index=0)

    _ = target_path.write_text(json.dumps({"text": "real file"}), encoding="utf-8")
    symlink_path.symlink_to(target_path)

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_FILE", str(symlink_path))

    with pytest.raises(RuntimeError, match="symlink"):
        _ = call_llm(request_path, response_path)


def test_response_dir_oversize_file_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    responses_dir = tmp_path / "responses"
    responses_dir.mkdir()
    _write_request(request_path, segment_index=2)

    oversize_path = responses_dir / "seg_002.json"
    _ = oversize_path.write_bytes(b"x" * (5 * 1024 * 1024 + 1))

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_DIR", str(responses_dir))

    with pytest.raises(RuntimeError, match="exceeds 5 MB"):
        _ = call_llm(request_path, response_path)


def test_response_file_requires_absolute_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    _write_request(request_path, segment_index=0)

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_FILE", "relative/path.json")

    with pytest.raises(RuntimeError, match="absolute path"):
        _ = call_llm(request_path, response_path)


def test_response_dir_requires_absolute_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    _write_request(request_path, segment_index=0)

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_DIR", "relative/dir")

    with pytest.raises(RuntimeError, match="absolute path"):
        _ = call_llm(request_path, response_path)


def test_response_dir_symlink_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    real_dir = tmp_path / "real_responses"
    real_dir.mkdir()
    symlink_dir = tmp_path / "link_responses"
    symlink_dir.symlink_to(real_dir)
    _write_request(request_path, segment_index=0)

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_DIR", str(symlink_dir))

    with pytest.raises(RuntimeError, match="symlink"):
        _ = call_llm(request_path, response_path)


def test_response_dir_missing_raw_text_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    responses_dir = tmp_path / "responses"
    responses_dir.mkdir()
    _write_request(request_path, segment_index=0)

    _ = (responses_dir / "seg_000.json").write_text(
        json.dumps({"model_id": "test", "text": "no raw_text field"}), encoding="utf-8"
    )

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_DIR", str(responses_dir))

    with pytest.raises(RuntimeError, match="raw_text"):
        _ = call_llm(request_path, response_path)


def test_response_file_missing_raw_text_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    fixture_path = tmp_path / "llm_response.json"
    _write_request(request_path, segment_index=0)

    _ = fixture_path.write_text(
        json.dumps({"model_id": "test", "text": "no raw_text"}), encoding="utf-8"
    )

    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_RESPONSE_FILE", str(fixture_path))

    with pytest.raises(RuntimeError, match="raw_text"):
        _ = call_llm(request_path, response_path)
