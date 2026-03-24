#!/Users/good/work/movie-pipeline/.venv/bin/python
"""LLM callback adapter for movie-pipeline modules.
Reads request.json, calls OpenAI-compatible API, writes response.json.
Author: Jimi
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

_API_BASE = "http://127.0.0.1:8070/v1"
_API_KEY = "sk-cpa-local-84e34f7770d93af1e98e45856f0c31e6"
_DEFAULT_MODEL = "gpt-5.4"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    request_path = Path(args.request)
    output_path = Path(args.output)

    with request_path.open("r", encoding="utf-8") as f:
        request_payload = json.load(f)

    messages = request_payload.get("messages", [])
    sampling = request_payload.get("sampling_params", {})
    model_id = request_payload.get("model_id", _DEFAULT_MODEL)
    if model_id == "default":
        model_id = _DEFAULT_MODEL

    body = {
        "model": model_id,
        "messages": messages,
        "temperature": sampling.get("temperature", 0.7),
        "max_tokens": sampling.get("max_tokens", 4000),
    }
    if sampling.get("stop"):
        body["stop"] = sampling["stop"]

    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{_API_BASE}/chat/completions",
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {_API_KEY}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"LLM API call failed: {exc}", file=sys.stderr)
        sys.exit(1)

    choice = result.get("choices", [{}])[0]
    raw_text = choice.get("message", {}).get("content", "")
    usage = result.get("usage", {})

    response = {
        "model_id": result.get("model", model_id),
        "raw_text": raw_text,
        "usage": {
            "input_tokens": usage.get("prompt_tokens", 0),
            "output_tokens": usage.get("completion_tokens", 0),
        },
    }

    with output_path.open("w", encoding="utf-8") as f:
        json.dump(response, f, ensure_ascii=False, indent=2)
        f.write("\n")


if __name__ == "__main__":
    main()
