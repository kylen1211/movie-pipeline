# Author: Jimi
"""Stage 4 worker — shot merge subprocess.

Reads shot_index.json + asr_transcript.json, runs the merge algorithm,
and writes sequence_index.json.

Exit codes: 0 (success), 10 (retryable), 30 (unrecoverable).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import sys
import types
from collections.abc import Callable
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] stage4 %(levelname)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("stage4_worker")

JsonDict = dict[str, object]

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_UNRECOVERABLE = 30

_LIB_DIR = Path(__file__).resolve().parent


def _load_sibling_module(name: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, _LIB_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_json(path: Path) -> JsonDict:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        msg = f"Expected JSON object in {path}"
        raise ValueError(msg)
    return data


def _write_json(path: Path, payload: JsonDict) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="stage4_worker")
    _ = p.add_argument("--shot-index", required=True, help="Path to shot_index.json")
    _ = p.add_argument("--asr-transcript", required=True, help="Path to asr_transcript.json")
    _ = p.add_argument("--output-dir", required=True, help="Output directory")
    _ = p.add_argument("--source-hash", required=True)
    _ = p.add_argument("--params-hash", required=True)
    _ = p.add_argument("--proxy-fps", type=float, required=True)
    _ = p.add_argument("--merge-dialogue-gap-sec", type=float, default=2.0)
    _ = p.add_argument("--merge-time-window-sec", type=float, default=2.0)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    shot_index_path = Path(args.shot_index)
    asr_path = Path(args.asr_transcript)
    output_dir = Path(args.output_dir)

    if not shot_index_path.exists():
        logger.error("shot_index.json not found: %s", shot_index_path)
        return EXIT_UNRECOVERABLE
    if not asr_path.exists():
        logger.error("asr_transcript.json not found: %s", asr_path)
        return EXIT_UNRECOVERABLE

    try:
        shot_index = _load_json(shot_index_path)
        asr_transcript = _load_json(asr_path)
    except (json.JSONDecodeError, ValueError) as exc:
        logger.error("Failed to parse input JSON: %s", exc)
        return EXIT_UNRECOVERABLE

    shots = shot_index.get("shots", [])
    if not isinstance(shots, list):
        logger.error("shot_index.shots is not a list")
        return EXIT_UNRECOVERABLE

    segments = asr_transcript.get("segments", [])
    if not isinstance(segments, list):
        logger.error("asr_transcript.segments is not a list")
        return EXIT_UNRECOVERABLE

    try:
        _merge_mod = _load_sibling_module("merge")
        _build_blocks: Callable[[list[JsonDict], float], list[JsonDict]] = (
            _merge_mod.build_dialogue_blocks
        )
        _merge_shots: Callable[..., list[JsonDict]] = _merge_mod.merge_shots_to_sequences

        dialogue_blocks = _build_blocks(
            segments,
            args.merge_dialogue_gap_sec,
        )
        sequences: list[JsonDict] = _merge_shots(
            shots,
            dialogue_blocks,
            time_window_sec=args.merge_time_window_sec,
        )
    except Exception as exc:
        logger.error("Merge algorithm failed: %s", exc)
        return EXIT_RETRYABLE

    sequence_index: JsonDict = {
        "version": "0.1",
        "source_hash": args.source_hash,
        "params_hash": args.params_hash,
        "proxy_fps": args.proxy_fps,
        "total_sequences": len(sequences),
        "sequences": sequences,
    }

    output_path = output_dir / "sequence_index.json"
    try:
        _write_json(output_path, sequence_index)
    except OSError as exc:
        logger.error("Failed to write sequence_index.json: %s", exc)
        return EXIT_RETRYABLE

    logger.info(
        "Stage 4 complete: %d sequences from %d shots",
        len(sequences),
        len(shots),
    )
    return EXIT_SUCCESS


if __name__ == "__main__":
    raise SystemExit(main())
