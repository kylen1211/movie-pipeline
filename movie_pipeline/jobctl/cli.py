from __future__ import annotations

import argparse
import re
from typing import cast

from movie_pipeline.core.paths import PROJECT_ROOT
from movie_pipeline.jobctl.commands import (
    cmd_approve,
    cmd_checkpoint,
    cmd_init,
    cmd_merge_result,
    cmd_resume,
    cmd_start_stage,
    cmd_validate,
)

RUN_ID_PATTERN = re.compile(r"^run_\d{8}_\d+$")


def _latest_run_id() -> str:
    runs_dir = PROJECT_ROOT / "runs"
    if not runs_dir.exists():
        raise ValueError("No runs directory found, please run jobctl init first")
    run_ids = sorted(
        path.name
        for path in runs_dir.iterdir()
        if path.is_dir() and RUN_ID_PATTERN.match(path.name)
    )
    if not run_ids:
        raise ValueError("No run found, please run jobctl init first")
    return run_ids[-1]


def _resolve_run_id(run_id: str | None) -> str:
    return run_id if run_id else _latest_run_id()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobctl")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init")
    _ = init_parser.add_argument("--movie", required=True)
    _ = init_parser.add_argument("--run-id")
    _ = init_parser.add_argument("--language-preset")

    merge_parser = subparsers.add_parser("merge-result")
    _ = merge_parser.add_argument("--module", required=True)
    _ = merge_parser.add_argument("--result", required=True)
    _ = merge_parser.add_argument("--run-id")

    validate_parser = subparsers.add_parser("validate")
    _ = validate_parser.add_argument("--strict", action="store_true")
    _ = validate_parser.add_argument("--run-id")

    checkpoint_parser = subparsers.add_parser("checkpoint")
    _ = checkpoint_parser.add_argument("--gate", required=True)
    _ = checkpoint_parser.add_argument("--strict", action="store_true")
    _ = checkpoint_parser.add_argument("--run-id")

    start_stage_parser = subparsers.add_parser("start-stage")
    _ = start_stage_parser.add_argument("--stage", required=True)
    _ = start_stage_parser.add_argument("--run-id")

    approve_parser = subparsers.add_parser("approve")
    _ = approve_parser.add_argument("--stage", required=True)
    _ = approve_parser.add_argument("--run-id")

    resume_parser = subparsers.add_parser("resume")
    _ = resume_parser.add_argument("--from", dest="from_stage", required=True)
    _ = resume_parser.add_argument("--run-id")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = cast(str, args.command)

    if command == "init":
        movie = cast(str, args.movie)
        init_run_id = cast(str | None, args.run_id)
        lang_preset = cast(str | None, args.language_preset)
        _ = cmd_init(movie_path=movie, run_id=init_run_id, language_preset=lang_preset)
        return 0

    run_id = _resolve_run_id(cast(str | None, args.run_id))
    if command == "merge-result":
        module_name = cast(str, args.module)
        result_path = cast(str, args.result)
        cmd_merge_result(run_id=run_id, module_name=module_name, result_path=result_path)
        return 0
    if command == "validate":
        strict = cast(bool, args.strict)
        cmd_validate(run_id=run_id, strict=strict)
        return 0
    if command == "checkpoint":
        gate_id = cast(str, args.gate)
        strict = cast(bool, args.strict)
        exit_code = cmd_checkpoint(run_id=run_id, gate_id=gate_id, strict=strict)
        return exit_code
    if command == "start-stage":
        stage = cast(str, args.stage)
        exit_code = cmd_start_stage(run_id=run_id, stage=stage)
        return exit_code
    if command == "approve":
        stage = cast(str, args.stage)
        exit_code = cmd_approve(run_id=run_id, stage=stage)
        return exit_code
    if command == "resume":
        from_stage = cast(str, args.from_stage)
        exit_code = cmd_resume(run_id=run_id, from_stage=from_stage)
        return exit_code

    parser.error(f"Unknown command: {command}")


if __name__ == "__main__":
    raise SystemExit(main())
