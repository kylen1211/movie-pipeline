from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from typing import Callable, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

run = import_module("run")
should_retry_low_coverage_asr = cast(Callable[..., bool], run._should_retry_low_coverage_asr)
accept_sparse_asr_after_retry = cast(Callable[..., bool], run._accept_sparse_asr_after_retry)
build_retry_stage2_args = cast(Callable[..., list[str]], run._build_retry_stage2_args)


def test_should_retry_low_coverage_asr_without_subtitle_below_guard_floor() -> None:
    assert should_retry_low_coverage_asr(asr_coverage=0.143, has_subtitle=False) is True


def test_should_not_retry_low_coverage_asr_when_subtitle_exists() -> None:
    assert should_retry_low_coverage_asr(asr_coverage=0.143, has_subtitle=True) is False


def test_should_retry_low_coverage_asr_until_pass_floor_is_met() -> None:
    assert should_retry_low_coverage_asr(asr_coverage=0.15, has_subtitle=False) is True


def test_should_not_retry_low_coverage_asr_once_pass_floor_is_met() -> None:
    assert should_retry_low_coverage_asr(asr_coverage=0.30, has_subtitle=False) is False


def test_accept_sparse_asr_after_retry_when_floor_is_met() -> None:
    assert (
        accept_sparse_asr_after_retry(
            asr_coverage=0.206,
            has_subtitle=False,
            asr_retry_attempted=True,
            min_coverage=0.15,
        )
        is True
    )


def test_reject_sparse_asr_without_retry() -> None:
    assert (
        accept_sparse_asr_after_retry(
            asr_coverage=0.206,
            has_subtitle=False,
            asr_retry_attempted=False,
            min_coverage=0.15,
        )
        is False
    )


def test_retry_stage2_args_upgrades_tiny_model_to_small() -> None:
    stage2_args = [
        "--input-audio",
        "audio.wav",
        "--output-dir",
        "out",
        "--source-hash",
        "x",
        "--model",
        "tiny",
    ]

    retry_args = build_retry_stage2_args(stage2_args=stage2_args, asr_model="tiny")

    assert retry_args[retry_args.index("--model") + 1] == "small"
    assert stage2_args[stage2_args.index("--model") + 1] == "tiny"


def test_retry_stage2_args_upgrades_small_model_to_medium() -> None:
    stage2_args = [
        "--input-audio",
        "audio.wav",
        "--output-dir",
        "out",
        "--source-hash",
        "x",
        "--model",
        "small",
    ]

    retry_args = build_retry_stage2_args(stage2_args=stage2_args, asr_model="small")

    assert retry_args[retry_args.index("--model") + 1] == "medium"
