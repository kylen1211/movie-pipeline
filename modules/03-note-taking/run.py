from __future__ import annotations

# Author: Jimi

import argparse
import hashlib
import importlib.util
import json
import logging
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path
from collections.abc import Callable
from typing import cast

from movie_pipeline.core.events import append_event
from movie_pipeline.core.hashing import file_sha256
from movie_pipeline.core.log import get_logger
from movie_pipeline.core.paths import get_run_dir
from movie_pipeline.core.result import write_result
from movie_pipeline.core.schema import validate_manifest

JsonDict = dict[str, object]

MODULE_NAME = "03-note-taking"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_DEGRADED = 20
EXIT_UNRECOVERABLE = 30

_WORKERS_DIR = Path(__file__).resolve().parent / "lib"
_ASR_RETRY_GUARD_FLOOR = 0.15
_ASR_RETRY_EPSILON = 1e-6


def _load_lib_module(name: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, _WORKERS_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load lib/{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class NoteFailure(RuntimeError):
    code: str
    tier: str
    message: str
    details: JsonDict

    def __init__(
        self,
        *,
        code: str,
        tier: str,
        message: str,
        details: JsonDict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.tier = tier
        self.message = message
        self.details = details or {}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=MODULE_NAME)
    _ = parser.add_argument("--input-manifest", required=True)
    _ = parser.add_argument("--output-dir", required=True)
    _ = parser.add_argument("--run-id", required=True)
    _ = parser.add_argument("--resume", action="store_true")
    _ = parser.add_argument("--force", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    start_ts = time.perf_counter()
    args = build_parser().parse_args(argv)
    run_id = cast(str, args.run_id)
    output_dir = Path(cast(str, args.output_dir)).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    logger = _build_logger(run_id=run_id)
    logger.info("Starting %s", MODULE_NAME)
    append_event(run_id, {"event": "module_start", "module": MODULE_NAME})

    manifest: JsonDict = {}
    manifest_path = Path(cast(str, args.input_manifest)).expanduser().resolve()
    degraded = False

    try:
        manifest = _load_manifest(manifest_path)
        if cast(bool, args.force):
            _clean_outputs(output_dir)

        params = _as_dict(manifest.get("params"))
        inputs = _as_inputs(manifest.get("inputs"))

        proxy_input = _find_input(inputs, "proxy_video")
        audio_input = _find_input(inputs, "source_audio")
        metadata_input = _find_input(inputs, "media_metadata")
        subtitle_input = _find_input_optional(inputs, "subtitle")

        proxy_path = _resolve_input_path(proxy_input, run_id)
        audio_path = _resolve_input_path(audio_input, run_id)
        metadata_path = _resolve_input_path(metadata_input, run_id)
        subtitle_path = _resolve_input_path(subtitle_input, run_id) if subtitle_input else None

        for label, p in [
            ("proxy_video", proxy_path),
            ("source_audio", audio_path),
            ("media_metadata", metadata_path),
        ]:
            if not p.exists():
                raise NoteFailure(
                    code="NOTE_INPUT_NOT_FOUND",
                    tier="unrecoverable",
                    message=f"{label} not found: {p}",
                )

        metadata = _load_json(metadata_path)
        proxy_meta = _as_dict(metadata.get("proxy"))
        proxy_fps = _to_float(proxy_meta.get("fps"), 25.0)
        proxy_duration_sec = _to_float(proxy_meta.get("duration_sec"), 0.0)
        if proxy_duration_sec <= 0.0:
            raise NoteFailure(
                code="NOTE_INVALID_DURATION",
                tier="unrecoverable",
                message="proxy_duration_sec is zero or negative; metadata may be corrupt",
                details={"proxy_duration_sec": proxy_duration_sec},
            )

        adaptive_threshold = _to_float(params.get("adaptive_threshold"), 3.0)
        min_scene_len = _to_int(params.get("detector_min_scene_len"), 15)
        window_width = _to_int(params.get("detector_window_width"), 2)
        min_content_val = _to_float(params.get("detector_min_content_val"), 15.0)
        asr_model = _to_str(params.get("asr_model"), "medium")
        asr_language = params.get("asr_language")
        merge_dialogue_gap = _to_float(params.get("merge_dialogue_gap_sec"), 2.0)
        merge_time_window = _to_float(params.get("merge_time_window_sec"), 2.0)
        stage5_model_id = _to_str(params.get("stage5_model_id"), "default")
        stage5_batch_size = max(1, _to_int(params.get("stage5_batch_size"), 15))
        min_asr_coverage = max(0.0, min(1.0, _to_float(params.get("min_asr_coverage"), 0.15)))
        pass_asr_coverage = max(0.0, min(1.0, _to_float(params.get("pass_asr_coverage"), 0.3)))

        proxy_sha = _to_str(proxy_input.get("sha256"), file_sha256(proxy_path))
        audio_sha = _to_str(audio_input.get("sha256"), file_sha256(audio_path))
        subtitle_sha = ""
        if subtitle_path and subtitle_path.exists():
            subtitle_sha = _to_str(
                subtitle_input.get("sha256") if subtitle_input else None, file_sha256(subtitle_path)
            )

        source_hash = _compute_hash(proxy_sha, audio_sha, subtitle_sha, MODULE_VERSION)
        stage1_params_hash = _compute_hash(
            "AdaptiveDetector",
            str(adaptive_threshold),
            str(min_scene_len),
            str(window_width),
            str(min_content_val),
        )
        stage2_params_hash = _compute_hash(asr_model, str(asr_language))
        stage4_params_hash = _compute_hash(str(merge_dialogue_gap), str(merge_time_window))
        stage5_params_hash = _compute_hash(stage5_model_id, str(stage5_batch_size))

        resume = cast(bool, args.resume)
        stage_times: JsonDict = {}

        if not _stage_cached(
            output_dir / "shot_index.json", source_hash, stage1_params_hash, resume
        ):
            t0 = time.perf_counter()
            timeout = max(proxy_duration_sec * 2, 300)
            _run_worker(
                "stage1_worker.py",
                [
                    "--input-video",
                    str(proxy_path),
                    "--output-dir",
                    str(output_dir),
                    "--source-hash",
                    source_hash,
                    "--params-hash",
                    stage1_params_hash,
                    "--proxy-fps",
                    str(proxy_fps),
                    "--proxy-duration-sec",
                    str(proxy_duration_sec),
                    "--adaptive-threshold",
                    str(adaptive_threshold),
                    "--min-scene-len",
                    str(min_scene_len),
                    "--window-width",
                    str(window_width),
                    "--min-content-val",
                    str(min_content_val),
                ],
                timeout=timeout,
                stage_name="stage1",
                output_dir=output_dir,
                logger=logger,
            )
            _write_stage_done(output_dir, 1, output_dir / "shot_index.json")
            stage_times["stage1_time_sec"] = round(time.perf_counter() - t0, 3)
        else:
            logger.info("Stage 1 cache hit, skipping")

        stage2_timeout = max(proxy_duration_sec * 10, 600)
        stage2_args = [
            "--input-audio",
            str(audio_path),
            "--output-dir",
            str(output_dir),
            "--source-hash",
            source_hash,
            "--model",
            asr_model,
        ]
        if asr_language and isinstance(asr_language, str):
            stage2_args.extend(["--language", asr_language])
        if subtitle_path and subtitle_path.exists():
            stage2_args.extend(["--subtitle-path", str(subtitle_path)])

        if not _stage_cached(
            output_dir / "asr_transcript.json", source_hash, stage2_params_hash, resume
        ):
            t0 = time.perf_counter()
            _run_stage2(
                output_dir=output_dir,
                stage2_args=stage2_args,
                timeout=stage2_timeout,
                logger=logger,
            )
            stage_times["stage2_time_sec"] = round(time.perf_counter() - t0, 3)
        else:
            logger.info("Stage 2 cache hit, skipping")

        if not _stage_cached(
            output_dir / "sequence_index.json", source_hash, stage4_params_hash, resume
        ):
            t0 = time.perf_counter()
            _run_stage4(
                output_dir=output_dir,
                source_hash=source_hash,
                stage4_params_hash=stage4_params_hash,
                proxy_fps=proxy_fps,
                merge_dialogue_gap=merge_dialogue_gap,
                merge_time_window=merge_time_window,
                logger=logger,
            )
            stage_times["stage4_time_sec"] = round(time.perf_counter() - t0, 3)
        else:
            logger.info("Stage 4 cache hit, skipping")

        stage5_fallback_applied = False
        if not _stage5_cached(
            output_dir / "sequence_index.json", source_hash, stage5_params_hash, resume
        ):
            t0 = time.perf_counter()
            stage4_sequence_backup = _load_json(output_dir / "sequence_index.json")
            try:
                _run_stage5(
                    output_dir=output_dir,
                    source_hash=source_hash,
                    stage5_params_hash=stage5_params_hash,
                    stage5_model_id=stage5_model_id,
                    stage5_batch_size=stage5_batch_size,
                    logger=logger,
                )
            except NoteFailure as stage5_exc:
                stage5_fallback_applied = True
                logger.warning(
                    "Stage 5 failed, continue with fallback labels: %s %s",
                    stage5_exc.code,
                    stage5_exc.message,
                )
                _write_json(output_dir / "sequence_index.json", stage4_sequence_backup)
                _apply_stage5_fallback_labels(output_dir / "sequence_index.json")
            stage_times["stage5_time_sec"] = round(time.perf_counter() - t0, 3)
        else:
            logger.info("Stage 5 cache hit, skipping")

        t0 = time.perf_counter()
        _run_stage6_source_qc(
            output_dir=output_dir,
            proxy_path=proxy_path,
            proxy_duration_sec=proxy_duration_sec,
            logger=logger,
        )
        stage_times["stage6_time_sec"] = round(time.perf_counter() - t0, 3)

        shot_index = _load_json(output_dir / "shot_index.json")
        asr_transcript = _load_json(output_dir / "asr_transcript.json")
        sequence_index = _load_json(output_dir / "sequence_index.json")

        shots = cast(list[JsonDict], shot_index.get("shots", []))
        segments = cast(list[JsonDict], asr_transcript.get("segments", []))
        sequences = cast(list[JsonDict], sequence_index.get("sequences", []))

        _validate_mod = _load_lib_module("validate")
        _NoteValidationError = _validate_mod.NoteValidationError
        _validate_shot_count: Callable[[int, float], None] = _validate_mod.validate_shot_count
        _validate_keyframes: Callable[[list[JsonDict], Path], None] = (
            _validate_mod.validate_keyframes
        )
        _compute_asr_coverage: Callable[[list[JsonDict], float], float] = (
            _validate_mod.compute_asr_coverage_ratio
        )
        _validate_asr_cov = _validate_mod.validate_asr_coverage
        _validate_seq_count: Callable[[int, int], None] = _validate_mod.validate_sequence_count

        try:
            _validate_shot_count(len(shots), proxy_duration_sec)
            _validate_keyframes(shots, output_dir)
            asr_coverage: float = _compute_asr_coverage(segments, proxy_duration_sec)
            has_subtitle = subtitle_path is not None and subtitle_path.exists()
            asr_retry_attempted = False
            asr_retry_improved = False
            if _should_retry_low_coverage_asr(
                asr_coverage=asr_coverage,
                has_subtitle=has_subtitle,
                pass_coverage=pass_asr_coverage,
            ):
                asr_retry_attempted = True
                backup_asr_transcript = asr_transcript
                backup_sequence_index = sequence_index
                backup_segments = segments
                backup_sequences = sequences
                backup_coverage = asr_coverage

                retry_target = max(_ASR_RETRY_GUARD_FLOOR, pass_asr_coverage)
                logger.warning(
                    "ASR coverage %.3f below target floor %.3f (guard=%.3f, pass=%.3f) without subtitles; retrying stage2/stage4 once",
                    asr_coverage,
                    retry_target,
                    _ASR_RETRY_GUARD_FLOOR,
                    pass_asr_coverage,
                )
                retry_stage2_args = _build_retry_stage2_args(
                    stage2_args=stage2_args, asr_model=asr_model
                )
                retry_model = _extract_stage2_model(retry_stage2_args)
                if retry_model != asr_model:
                    logger.info(
                        "Retrying ASR with upgraded model: %s -> %s", asr_model, retry_model
                    )
                _cleanup_incomplete_stage("stage2", output_dir)
                _cleanup_incomplete_stage("stage4", output_dir)
                _cleanup_incomplete_stage("stage5", output_dir)
                retry_t0 = time.perf_counter()
                _run_stage2(
                    output_dir=output_dir,
                    stage2_args=retry_stage2_args,
                    timeout=stage2_timeout,
                    logger=logger,
                    stage_name="stage2-retry",
                )
                _run_stage4(
                    output_dir=output_dir,
                    source_hash=source_hash,
                    stage4_params_hash=stage4_params_hash,
                    proxy_fps=proxy_fps,
                    merge_dialogue_gap=merge_dialogue_gap,
                    merge_time_window=merge_time_window,
                    logger=logger,
                    stage_name="stage4-retry",
                )
                stage_times["stage2_retry_time_sec"] = round(time.perf_counter() - retry_t0, 3)

                retry_asr_transcript = _load_json(output_dir / "asr_transcript.json")
                retry_sequence_index = _load_json(output_dir / "sequence_index.json")
                retry_segments = cast(list[JsonDict], retry_asr_transcript.get("segments", []))
                retry_sequences = cast(list[JsonDict], retry_sequence_index.get("sequences", []))
                retry_coverage = _compute_asr_coverage(retry_segments, proxy_duration_sec)

                if retry_coverage + _ASR_RETRY_EPSILON >= backup_coverage:
                    asr_transcript = retry_asr_transcript
                    asr_coverage = retry_coverage
                    asr_retry_improved = retry_coverage > backup_coverage + _ASR_RETRY_EPSILON

                    # Re-run Stage 5 on retry sequences so enrichment is not lost.
                    # .stage5.done was already cleaned at line above; stage5 will run fresh.
                    retry_stage5_t0 = time.perf_counter()
                    retry_stage4_backup = _load_json(output_dir / "sequence_index.json")
                    try:
                        _run_stage5(
                            output_dir=output_dir,
                            source_hash=source_hash,
                            stage5_params_hash=stage5_params_hash,
                            stage5_model_id=stage5_model_id,
                            stage5_batch_size=stage5_batch_size,
                            logger=logger,
                            stage_name="stage5-retry",
                        )
                    except NoteFailure as stage5_retry_exc:
                        stage5_fallback_applied = True
                        logger.warning(
                            "Stage 5 retry failed, continue with fallback labels: %s %s",
                            stage5_retry_exc.code,
                            stage5_retry_exc.message,
                        )
                        _write_json(output_dir / "sequence_index.json", retry_stage4_backup)
                        _apply_stage5_fallback_labels(output_dir / "sequence_index.json")
                    stage_times["stage5_retry_time_sec"] = round(
                        time.perf_counter() - retry_stage5_t0, 3
                    )

                    # Reload enriched retry data
                    sequence_index = _load_json(output_dir / "sequence_index.json")
                    sequences = cast(list[JsonDict], sequence_index.get("sequences", []))
                    segments = cast(list[JsonDict], asr_transcript.get("segments", []))
                else:
                    asr_transcript = backup_asr_transcript
                    sequence_index = backup_sequence_index
                    segments = backup_segments
                    sequences = backup_sequences
                    asr_coverage = backup_coverage
                    _write_json(output_dir / "asr_transcript.json", backup_asr_transcript)
                    _write_json(output_dir / "sequence_index.json", backup_sequence_index)
                    _write_stage_done(output_dir, 2, output_dir / "asr_transcript.json")
                    _write_stage_done(output_dir, 4, output_dir / "sequence_index.json")

            coverage_result: str = _validate_asr_cov(
                asr_coverage,
                has_subtitle,
                min_coverage=min_asr_coverage,
                pass_coverage=pass_asr_coverage,
            )
            accepted_sparse_asr = _accept_sparse_asr_after_retry(
                asr_coverage=asr_coverage,
                has_subtitle=has_subtitle,
                asr_retry_attempted=asr_retry_attempted,
                min_coverage=min_asr_coverage,
            )
            if coverage_result == "degradable" and accepted_sparse_asr:
                coverage_result = "pass"
            _validate_seq_count(len(sequences), len(shots))
        except _NoteValidationError as ve:
            raise NoteFailure(
                code=ve.code,
                tier=ve.tier,
                message=ve.message,
                details=ve.details,
            ) from ve

        if coverage_result == "degradable":
            degraded = True

        asr_model_used = _to_str(asr_transcript.get("model"), asr_model)
        asr_language_detected = _to_str(asr_transcript.get("language"), "unknown")

        if asr_model_used == "subtitle_import":
            subtitle_source = "subtitle_import"
        elif len(segments) == 0:
            subtitle_source = "none"
        else:
            subtitle_source = "asr"

        scene_index = _build_scene_index(
            shot_index=shot_index,
            asr_transcript=asr_transcript,
            sequence_index=sequence_index,
            source_hash=source_hash,
            proxy_fps=proxy_fps,
            proxy_duration_sec=proxy_duration_sec,
            subtitle_source=subtitle_source,
            asr_model=asr_model_used,
            asr_language_detected=asr_language_detected,
            asr_coverage=asr_coverage,
        )
        _write_json(output_dir / "scene_index.json", scene_index)

        all_outputs = [
            ("scene_index", "scene_index.json"),
            ("shot_index", "shot_index.json"),
            ("asr_transcript", "asr_transcript.json"),
            ("sequence_index", "sequence_index.json"),
        ]
        outputs: list[JsonDict] = []
        for role, fname in all_outputs:
            fpath = output_dir / fname
            outputs.append({"role": role, "path": fname, "sha256": file_sha256(fpath)})

        metrics: JsonDict = {
            "proxy_duration_sec": proxy_duration_sec,
            "degraded": degraded,
            "shot_count": len(shots),
            "asr_segment_count": len(segments),
            "asr_coverage_ratio": round(asr_coverage, 3),
            "subtitle_source": subtitle_source,
            "asr_model": asr_model_used,
            "asr_language_detected": asr_language_detected,
            "subtitle_used": subtitle_source == "subtitle_import",
            "accepted_sparse_asr": accepted_sparse_asr,
            "sequence_count": len(sequences),
            "asr_retry_attempted": asr_retry_attempted,
            "asr_retry_improved": asr_retry_improved,
            "stage5_fallback_applied": stage5_fallback_applied,
            **stage_times,
        }

        merge_counts = _count_merge_reasons(sequences)
        metrics.update(merge_counts)

        stage5_metrics = _compute_stage5_metrics(sequence_index)
        metrics.update(cast(dict[str, object], stage5_metrics.get("metrics", {})))
        quality_flags = cast(JsonDict, stage5_metrics.get("quality_flags", {}))

        processing_time = round(time.perf_counter() - start_ts, 3)
        degrade_error = None
        if degraded:
            subtitle_used = bool(metrics.get("subtitle_used", False))
            degrade_error = {
                "code": "NOTE_ASR_DEGRADED",
                "tier": "degradable",
                "message": (
                    "ASR fell back to subtitle import"
                    if subtitle_used
                    else "ASR coverage improved but remains below the module pass target"
                ),
                "details": {"subtitle_used": subtitle_used},
            }

        result: JsonDict = {
            "schema_version": "1.0",
            "ok": not degraded,
            "module_name": MODULE_NAME,
            "module_version": MODULE_VERSION,
            "run_id": run_id,
            "attempt": _to_int(manifest.get("attempt"), 1),
            "inputs_hash": _manifest_inputs_hash(manifest),
            "outputs": outputs,
            "metrics": metrics,
            "quality_flags": quality_flags,
            "provenance": _build_provenance(manifest),
            "error": degrade_error,
            "processing_time_sec": processing_time,
        }

        _ = write_result(output_dir, result)
        logger.info("%s completed", MODULE_NAME)
        return EXIT_DEGRADED if degraded else EXIT_SUCCESS

    except NoteFailure as exc:
        processing_time = round(time.perf_counter() - start_ts, 3)
        logger.error("%s failed: %s", exc.code, exc.message)
        failure_result = _build_failure_result(manifest, run_id, processing_time, exc)
        _ = write_result(output_dir, failure_result)
        return _tier_to_exit(exc.tier)
    except Exception as exc:
        processing_time = round(time.perf_counter() - start_ts, 3)
        logger.exception("Unexpected error in %s: %s", MODULE_NAME, exc)
        failure_result: JsonDict = {
            "schema_version": "1.0",
            "ok": False,
            "module_name": MODULE_NAME,
            "module_version": MODULE_VERSION,
            "run_id": run_id,
            "attempt": _to_int(manifest.get("attempt"), 1),
            "inputs_hash": _manifest_inputs_hash(manifest) if manifest else "",
            "outputs": [],
            "metrics": {"degraded": False},
            "provenance": _build_provenance(manifest),
            "error": {
                "code": "NOTE_UNEXPECTED",
                "tier": "unrecoverable",
                "message": f"Unexpected error: {exc}",
                "details": {"error_type": type(exc).__name__},
            },
            "processing_time_sec": processing_time,
        }
        _ = write_result(output_dir, failure_result)
        return EXIT_UNRECOVERABLE


def _run_worker(
    worker_name: str,
    worker_args: list[str],
    *,
    timeout: float,
    stage_name: str,
    output_dir: Path,
    logger: logging.Logger,
) -> None:
    worker_path = _WORKERS_DIR / worker_name
    cmd = [sys.executable, str(worker_path), *worker_args]
    logger.info("Running %s (timeout=%.0fs)", stage_name, timeout)
    try:
        proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True, check=False)
    except subprocess.TimeoutExpired:
        _cleanup_incomplete_stage(stage_name, output_dir)
        raise NoteFailure(
            code="NOTE_STAGE_TIMEOUT",
            tier="retryable",
            message=f"{stage_name} timed out after {timeout:.0f}s",
            details={"stage": stage_name, "timeout_sec": timeout},
        )

    if proc.stderr:
        for line in proc.stderr.strip().splitlines()[-10:]:
            logger.info("[%s] %s", stage_name, line)

    if proc.returncode == EXIT_SUCCESS:
        return
    if proc.returncode == EXIT_RETRYABLE:
        raise NoteFailure(
            code=f"NOTE_{stage_name.upper()}_FAILED",
            tier="retryable",
            message=f"{stage_name} exited with retryable error",
            details={"stderr": proc.stderr[-500:] if proc.stderr else ""},
        )
    raise NoteFailure(
        code=f"NOTE_{stage_name.upper()}_FAILED",
        tier="unrecoverable",
        message=f"{stage_name} exited with code {proc.returncode}",
        details={"exit_code": proc.returncode, "stderr": proc.stderr[-500:] if proc.stderr else ""},
    )


def _run_stage2(
    *,
    output_dir: Path,
    stage2_args: list[str],
    timeout: float,
    logger: logging.Logger,
    stage_name: str = "stage2",
) -> None:
    _run_worker(
        "stage2_worker.py",
        stage2_args,
        timeout=timeout,
        stage_name=stage_name,
        output_dir=output_dir,
        logger=logger,
    )
    _write_stage_done(output_dir, 2, output_dir / "asr_transcript.json")


def _run_stage4(
    *,
    output_dir: Path,
    source_hash: str,
    stage4_params_hash: str,
    proxy_fps: float,
    merge_dialogue_gap: float,
    merge_time_window: float,
    logger: logging.Logger,
    stage_name: str = "stage4",
) -> None:
    _run_worker(
        "stage4_worker.py",
        [
            "--shot-index",
            str(output_dir / "shot_index.json"),
            "--asr-transcript",
            str(output_dir / "asr_transcript.json"),
            "--output-dir",
            str(output_dir),
            "--source-hash",
            source_hash,
            "--params-hash",
            stage4_params_hash,
            "--proxy-fps",
            str(proxy_fps),
            "--merge-dialogue-gap-sec",
            str(merge_dialogue_gap),
            "--merge-time-window-sec",
            str(merge_time_window),
        ],
        timeout=120,
        stage_name=stage_name,
        output_dir=output_dir,
        logger=logger,
    )
    _write_stage_done(output_dir, 4, output_dir / "sequence_index.json")


def _run_stage5(
    *,
    output_dir: Path,
    source_hash: str,
    stage5_params_hash: str,
    stage5_model_id: str,
    stage5_batch_size: int,
    logger: logging.Logger,
    stage_name: str = "stage5",
) -> None:
    _run_worker(
        "stage5_worker.py",
        [
            "--sequence-index",
            str(output_dir / "sequence_index.json"),
            "--keyframes-dir",
            str(output_dir / "keyframes"),
            "--output-dir",
            str(output_dir),
            "--source-hash",
            source_hash,
            "--params-hash",
            stage5_params_hash,
            "--model-id",
            stage5_model_id,
            "--batch-size",
            str(stage5_batch_size),
        ],
        timeout=300,
        stage_name=stage_name,
        output_dir=output_dir,
        logger=logger,
    )
    _write_stage_done(output_dir, 5, output_dir / "sequence_index.json")


def _run_stage6_source_qc(
    *,
    output_dir: Path,
    proxy_path: Path,
    proxy_duration_sec: float,
    logger: logging.Logger,
) -> None:
    stage6_mod = _load_lib_module("stage6_source_qc")
    seq_index_path = output_dir / "sequence_index.json"
    seq_data = _load_json(seq_index_path)
    sequences = seq_data.get("sequences")
    if not isinstance(sequences, list):
        logger.warning("Stage 6: no sequences found, skipping source QC")
        return

    keyframes_dir = output_dir / "keyframes"
    if not keyframes_dir.exists():
        logger.warning("Stage 6: keyframes dir not found, skipping source QC")
        return

    logger.info("Running stage6 source-qc (%d sequences)", len(sequences))
    stage6_mod.enrich_sequences_with_usability(
        sequences, keyframes_dir, proxy_duration_sec, proxy_path=proxy_path
    )

    blocked = [s for s in sequences if isinstance(s, dict) and not s.get("usable_for_broll", True)]
    logger.info(
        "Stage 6 complete: %d/%d usable, %d blocked",
        len(sequences) - len(blocked),
        len(sequences),
        len(blocked),
    )
    for s in blocked:
        logger.info(
            "  BLOCKED %s (%.1f-%.1fs): %s",
            s.get("id"),
            _to_float(s.get("start_sec")),
            _to_float(s.get("end_sec")),
            s.get("block_reasons"),
        )

    _write_json(seq_index_path, seq_data)
    _write_stage_done(output_dir, 6, seq_index_path)


def _should_retry_low_coverage_asr(
    *, asr_coverage: float, has_subtitle: bool, pass_coverage: float = 0.3
) -> bool:
    target_floor = max(_ASR_RETRY_GUARD_FLOOR, pass_coverage)
    return (not has_subtitle) and (asr_coverage + _ASR_RETRY_EPSILON < target_floor)


def _accept_sparse_asr_after_retry(
    *,
    asr_coverage: float,
    has_subtitle: bool,
    asr_retry_attempted: bool,
    min_coverage: float,
) -> bool:
    return (
        (not has_subtitle)
        and asr_retry_attempted
        and (asr_coverage + _ASR_RETRY_EPSILON >= min_coverage)
    )


def _build_retry_stage2_args(*, stage2_args: list[str], asr_model: str) -> list[str]:
    retry_args = list(stage2_args)
    retry_model = _retry_asr_model_name(asr_model)
    try:
        model_index = retry_args.index("--model") + 1
    except ValueError:
        return retry_args
    if model_index >= len(retry_args):
        return retry_args
    retry_args[model_index] = retry_model
    return retry_args


def _extract_stage2_model(stage2_args: list[str]) -> str:
    try:
        model_index = stage2_args.index("--model") + 1
    except ValueError:
        return ""
    if model_index >= len(stage2_args):
        return ""
    return _to_str(stage2_args[model_index])


def _retry_asr_model_name(asr_model: str) -> str:
    normalized = asr_model.strip().lower()
    if normalized == "tiny":
        return "small"
    if normalized == "small":
        return "medium"
    return asr_model


def _cleanup_incomplete_stage(stage_name: str, output_dir: Path) -> None:
    stage_files = {
        "stage1": ["shot_index.json"],
        "stage2": ["asr_transcript.json"],
        "stage4": ["sequence_index.json"],
        "stage5": ["sequence_index.json", ".stage5.done"],
        "stage6": [".stage6.done"],
    }
    for fname in stage_files.get(stage_name, []):
        fpath = output_dir / fname
        if fpath.exists():
            fpath.unlink()


def _stage_cached(product_path: Path, source_hash: str, params_hash: str, resume: bool) -> bool:
    if not resume and not product_path.exists():
        return False
    if not product_path.exists():
        return False
    try:
        data = _load_json(product_path)
        return (
            data.get("source_hash") == source_hash
            and data.get("params_hash", data.get("model")) == params_hash
        )
    except Exception:
        return False


def _stage5_cached(product_path: Path, source_hash: str, params_hash: str, resume: bool) -> bool:
    if not resume and not product_path.exists():
        return False
    if not product_path.exists():
        return False
    try:
        data = _load_json(product_path)
        return (
            data.get("source_hash") == source_hash and data.get("stage5_params_hash") == params_hash
        )
    except Exception:
        return False


def _write_stage_done(output_dir: Path, stage_num: int, product_path: Path) -> None:
    done_path = output_dir / f".stage{stage_num}.done"
    sha = file_sha256(product_path) if product_path.exists() else ""
    _ = done_path.write_text(sha, encoding="utf-8")


def _build_scene_index(
    *,
    shot_index: JsonDict,
    asr_transcript: JsonDict,
    sequence_index: JsonDict,
    source_hash: str,
    proxy_fps: float,
    proxy_duration_sec: float,
    subtitle_source: str,
    asr_model: str,
    asr_language_detected: str,
    asr_coverage: float,
) -> JsonDict:
    shots = cast(list[JsonDict], shot_index.get("shots", []))
    segments = cast(list[JsonDict], asr_transcript.get("segments", []))
    sequences = cast(list[JsonDict], sequence_index.get("sequences", []))

    shots_by_id: dict[str, JsonDict] = {}
    for shot in shots:
        sid = shot.get("id")
        if isinstance(sid, str):
            shots_by_id[sid] = shot

    segments_sorted = sorted(segments, key=lambda s: _to_float(s.get("start_sec")))

    scene_sequences: list[JsonDict] = []
    for seq in sequences:
        shot_ids = seq.get("shot_ids", [])
        if not isinstance(shot_ids, list):
            shot_ids = []

        seq_shots: list[JsonDict] = []
        for sid in shot_ids:
            if isinstance(sid, str) and sid in shots_by_id:
                s = shots_by_id[sid]
                seq_shots.append(
                    {
                        "id": sid,
                        "start_sec": s.get("start_sec"),
                        "end_sec": s.get("end_sec"),
                        "duration_sec": s.get("duration_sec"),
                        "keyframe_path": s.get("keyframe_path"),
                        "keyframe_status": s.get("keyframe_status", "ok"),
                    }
                )

        seq_start = _to_float(seq.get("start_sec"))
        seq_end = _to_float(seq.get("end_sec"))
        dialogue_segs: list[JsonDict] = []
        for seg in segments_sorted:
            seg_start = _to_float(seg.get("start_sec"))
            seg_end = _to_float(seg.get("end_sec"))
            if seg_start < seq_end and seg_end > seq_start:
                dialogue_segs.append(
                    {
                        "start_sec": seg.get("start_sec"),
                        "end_sec": seg.get("end_sec"),
                        "text": seg.get("text"),
                        "confidence": seg.get("confidence"),
                    }
                )

        scene_sequences.append(
            {
                "id": seq.get("id"),
                "start_sec": seq.get("start_sec"),
                "end_sec": seq.get("end_sec"),
                "duration_sec": seq.get("duration_sec"),
                "has_dialogue": seq.get("has_dialogue"),
                "dialogue_summary": seq.get("dialogue_summary"),
                "merge_reason": seq.get("merge_reason"),
                "merge_confidence": seq.get("merge_confidence"),
                "summary": seq.get("summary", ""),
                "characters": seq.get("characters", []),
                "emotion_tags": seq.get("emotion_tags", []),
                "narrative_function": seq.get("narrative_function", ""),
                "narrative_modifiers": seq.get("narrative_modifiers", []),
                "label_confidence": seq.get("label_confidence", 0.0),
                "label_source": seq.get("label_source", ""),
                "usable_for_broll": seq.get("usable_for_broll", True),
                "trim_head_sec": seq.get("trim_head_sec", 0.0),
                "block_reasons": seq.get("block_reasons", []),
                "qc_signals": seq.get("qc_signals", []),
                "shots": seq_shots,
                "dialogue_segments": dialogue_segs,
            }
        )

    return {
        "version": "0.1",
        "module_version": MODULE_VERSION,
        "source_hash": source_hash,
        "proxy_fps": proxy_fps,
        "proxy_duration_sec": proxy_duration_sec,
        "subtitle_source": subtitle_source,
        "asr_model": asr_model,
        "asr_language_detected": asr_language_detected,
        "summary": {
            "shot_count": len(shots),
            "sequence_count": len(sequences),
            "asr_segment_count": len(segments),
            "asr_coverage_ratio": round(asr_coverage, 3),
        },
        "sequences": scene_sequences,
    }


def _count_merge_reasons(sequences: list[JsonDict]) -> JsonDict:
    dialogue = 0
    time_window = 0
    no_merge = 0
    for seq in sequences:
        reason = seq.get("merge_reason")
        if reason == "dialogue_anchor":
            dialogue += 1
        elif reason == "time_window":
            time_window += 1
        else:
            no_merge += 1
    return {
        "merge_dialogue_count": dialogue,
        "merge_time_window_count": time_window,
        "no_merge_count": no_merge,
    }


def _apply_stage5_fallback_labels(sequence_index_path: Path) -> None:
    data = _load_json(sequence_index_path)
    sequences = data.get("sequences")
    if not isinstance(sequences, list):
        _write_json(sequence_index_path, data)
        return
    for seq in sequences:
        if not isinstance(seq, dict):
            continue
        seq.setdefault("summary", "")
        seq.setdefault("characters", [])
        seq.setdefault("emotion_tags", [])
        seq.setdefault("narrative_function", "")
        seq.setdefault("narrative_modifiers", [])
        seq.setdefault("label_confidence", 0.0)
        seq["label_source"] = "fallback"
    data["stage5_params_hash"] = "fallback"
    data["stage5_model_id"] = "fallback"
    data["stage5_batch_size"] = 0
    data["stage5_stats"] = {
        "llm_calls": 0,
        "fallback_count": len([s for s in sequences if isinstance(s, dict)]),
        "total_sequences": len([s for s in sequences if isinstance(s, dict)]),
    }
    _write_json(sequence_index_path, data)
    _write_stage_done(sequence_index_path.parent, 5, sequence_index_path)


def _compute_stage5_metrics(sequence_index: JsonDict) -> JsonDict:
    sequences_value = sequence_index.get("sequences")
    sequences = (
        [cast(JsonDict, s) for s in sequences_value if isinstance(s, dict)]
        if isinstance(sequences_value, list)
        else []
    )
    total_count = len(sequences)
    if total_count <= 0:
        return {
            "metrics": {
                "sequence_narrative_label_coverage": 0.0,
                "sequence_emotion_tag_coverage": 0.0,
                "sequence_summary_coverage": 0.0,
                "character_extraction_coverage": 0.0,
                "unique_narrative_labels": 0,
                "unique_emotion_tags": 0,
                "stage5_llm_calls": 0,
                "stage5_fallback_count": 0,
            },
            "quality_flags": {
                "semantic_labels_missing": True,
                "summaries_mostly_empty": True,
                "character_extraction_sparse": True,
            },
        }

    labeled_count = 0
    emotion_tagged_count = 0
    summarized_count = 0
    chars_count = 0
    unique_labels: set[str] = set()
    unique_emotions: set[str] = set()
    fallback_count = 0

    for seq in sequences:
        narrative_function = _to_str(seq.get("narrative_function"), "").strip()
        if narrative_function:
            labeled_count += 1
            unique_labels.add(narrative_function)

        summary = _to_str(seq.get("summary"), "").strip()
        if summary:
            summarized_count += 1

        emotions_value = seq.get("emotion_tags")
        emotions = (
            [e for e in emotions_value if isinstance(e, str) and e.strip()]
            if isinstance(emotions_value, list)
            else []
        )
        if emotions:
            emotion_tagged_count += 1
            for e in emotions:
                unique_emotions.add(e)

        chars_value = seq.get("characters")
        chars = (
            [c for c in chars_value if isinstance(c, str) and c.strip()]
            if isinstance(chars_value, list)
            else []
        )
        if chars:
            chars_count += 1

        if _to_str(seq.get("label_source"), "") == "fallback":
            fallback_count += 1

    labeled_coverage = round(labeled_count / total_count, 3)
    emotion_coverage = round(emotion_tagged_count / total_count, 3)
    summary_coverage = round(summarized_count / total_count, 3)
    char_coverage = round(chars_count / total_count, 3)

    stage5_stats = _as_dict(sequence_index.get("stage5_stats"))
    llm_call_count = _to_int(stage5_stats.get("llm_calls"), 0)

    return {
        "metrics": {
            "sequence_narrative_label_coverage": labeled_coverage,
            "sequence_emotion_tag_coverage": emotion_coverage,
            "sequence_summary_coverage": summary_coverage,
            "character_extraction_coverage": char_coverage,
            "unique_narrative_labels": len(unique_labels),
            "unique_emotion_tags": len(unique_emotions),
            "stage5_llm_calls": llm_call_count,
            "stage5_fallback_count": fallback_count,
        },
        "quality_flags": {
            "semantic_labels_missing": labeled_coverage < 0.5,
            "summaries_mostly_empty": summary_coverage < 0.5,
            "character_extraction_sparse": char_coverage < 0.3,
        },
    }


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists():
        raise NoteFailure(
            code="NOTE_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest not found: {path}",
        )
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise NoteFailure(
            code="NOTE_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest must be a JSON object",
        )
    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:
        raise NoteFailure(
            code="NOTE_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Schema validation failed: {exc}",
        ) from exc
    if str(manifest.get("module_name", "")) != MODULE_NAME:
        raise NoteFailure(
            code="NOTE_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"module_name must be {MODULE_NAME}",
        )
    return manifest


def _load_json(path: Path) -> JsonDict:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return cast(JsonDict, data)


def _write_json(path: Path, payload: JsonDict) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _find_input(inputs: list[JsonDict], role: str) -> JsonDict:
    for item in inputs:
        if item.get("role") == role:
            return item
    raise NoteFailure(
        code="NOTE_INVALID_MANIFEST",
        tier="unrecoverable",
        message=f"Missing required input role: {role}",
    )


def _find_input_optional(inputs: list[JsonDict], role: str) -> JsonDict | None:
    for item in inputs:
        if item.get("role") == role:
            return item
    return None


def _resolve_input_path(input_item: JsonDict, run_id: str) -> Path:
    raw_path = cast(str, input_item.get("path", ""))
    p = Path(raw_path)
    if p.is_absolute():
        return p
    run_dir = get_run_dir(run_id)
    return (run_dir / raw_path).resolve()


def _as_inputs(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        raise NoteFailure(
            code="NOTE_INVALID_MANIFEST", tier="unrecoverable", message="inputs must be an array"
        )
    return [cast(JsonDict, item) for item in value if isinstance(item, dict)]


def _as_dict(value: object) -> JsonDict:
    return cast(JsonDict, value) if isinstance(value, dict) else {}


def _to_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _to_int(value: object, default: int = 0) -> int:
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


def _to_str(value: object, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _compute_hash(*parts: str) -> str:
    digest = hashlib.sha256("".join(parts).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _manifest_inputs_hash(manifest: JsonDict) -> str:
    digest = hashlib.sha256(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    return f"sha256:{digest}"


def _build_provenance(manifest: JsonDict) -> JsonDict:
    return {
        "tool_versions": {"scenedetect": "0.6.x", "faster_whisper": "1.0.x"},
        "contracts_version": str(manifest.get("schema_version", "1.0")),
        "hostname": "mac-m1",
    }


def _build_failure_result(
    manifest: JsonDict, run_id: str, processing_time: float, exc: NoteFailure
) -> JsonDict:
    return {
        "schema_version": "1.0",
        "ok": False,
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": run_id,
        "attempt": _to_int(manifest.get("attempt"), 1),
        "inputs_hash": _manifest_inputs_hash(manifest) if manifest else "",
        "outputs": [],
        "metrics": {"degraded": False},
        "provenance": _build_provenance(manifest),
        "error": {
            "code": exc.code,
            "tier": exc.tier,
            "message": exc.message,
            "details": exc.details,
        },
        "processing_time_sec": processing_time,
    }


def _tier_to_exit(tier: str) -> int:
    if tier == "retryable":
        return EXIT_RETRYABLE
    if tier == "degradable":
        return EXIT_DEGRADED
    return EXIT_UNRECOVERABLE


def _clean_outputs(output_dir: Path) -> None:
    for name in (
        "result.json",
        "shot_index.json",
        "asr_transcript.json",
        "sequence_index.json",
        "scene_index.json",
        ".stage1.done",
        ".stage2.done",
        ".stage4.done",
        ".stage5.done",
        ".stage6.done",
    ):
        target = output_dir / name
        if target.exists():
            target.unlink()
    keyframes_dir = output_dir / "keyframes"
    if keyframes_dir.exists():
        shutil.rmtree(keyframes_dir)


def _build_logger(*, run_id: str) -> logging.Logger:
    logger = get_logger(MODULE_NAME)
    log_dir = get_run_dir(run_id) / "logs" / MODULE_NAME
    log_dir.mkdir(parents=True, exist_ok=True)
    file_path = log_dir / "run.log"
    target = str(file_path)
    for handler in logger.handlers:
        if isinstance(handler, logging.FileHandler) and handler.baseFilename == target:
            return logger
    handler = logging.FileHandler(file_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("[%(asctime)s] %(name)s %(levelname)s: %(message)s"))
    logger.addHandler(handler)
    return logger


if __name__ == "__main__":
    raise SystemExit(main())
