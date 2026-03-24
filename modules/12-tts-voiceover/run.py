from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib
import json
import logging
import re
import shutil
import socket
import subprocess
import time
from collections.abc import Awaitable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable, Protocol, cast

from movie_pipeline.core.events import append_event
from movie_pipeline.core.hashing import file_sha256
from movie_pipeline.core.log import get_logger
from movie_pipeline.core.paths import PROJECT_ROOT, get_artifacts_dir, get_run_dir
from movie_pipeline.core.result import write_result
from movie_pipeline.core.schema import validate_manifest

JsonDict = dict[str, object]


class _SynthesizerBase(Protocol):
    async def synthesize(
        self, text: str, voice: str, rate: str, pitch: str, volume: str
    ) -> tuple[bytes, list[JsonDict]]: ...


class _NormalizeLoudnessCallable(Protocol):
    def __call__(
        self,
        wav_path: Path,
        output_path: Path,
        target_lufs: float,
        measured: dict[str, float],
        *,
        output_sample_rate: int,
        output_channels: int,
    ) -> None: ...


MODULE_NAME = "12-tts-voiceover"
MODULE_VERSION = "0.1.0"

EXIT_SUCCESS = 0
EXIT_DEGRADED = 20
EXIT_UNRECOVERABLE = 30


class TTSFailure(RuntimeError):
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
    return asyncio.run(_amain(argv))


async def _amain(argv: list[str] | None = None) -> int:
    start_ts = time.perf_counter()
    parser = build_parser()
    args = parser.parse_args(argv)
    input_manifest = cast(str, args.input_manifest)
    output_dir_arg = cast(str, args.output_dir)
    run_id = cast(str, args.run_id)
    resume = cast(bool, args.resume)
    force = cast(bool, args.force)

    output_dir = Path(output_dir_arg).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    logger = _build_logger(run_id=run_id)
    logger.info("Starting %s", MODULE_NAME)
    append_event(run_id, {"event": "module_start", "module": MODULE_NAME})

    run_dir = get_run_dir(run_id)
    expected_output = get_artifacts_dir(run_id) / MODULE_NAME
    if output_dir != expected_output:
        logger.warning("output-dir differs from canonical artifacts path: %s", expected_output)
    run_dir.mkdir(parents=True, exist_ok=True)

    manifest: JsonDict = {}
    manifest_path = Path(input_manifest).expanduser().resolve()
    try:
        manifest = _load_manifest(manifest_path)
        if force:
            _clean_outputs(output_dir)
        result = await _execute(
            manifest=manifest,
            output_dir=output_dir,
            run_id=run_id,
            resume=resume,
            logger=logger,
        )
        processing_time = time.perf_counter() - start_ts
        result["processing_time_sec"] = round(processing_time, 3)
        _ = write_result(output_dir, result)
        logger.info("%s completed", MODULE_NAME)
        return EXIT_SUCCESS
    except TTSFailure as exc:
        processing_time = time.perf_counter() - start_ts
        logger.error("%s failed: %s", exc.code, exc.message)
        failure_result = _build_failure_result(
            manifest=manifest,
            run_id=run_id,
            processing_time=processing_time,
            code=exc.code,
            tier=exc.tier,
            message=exc.message,
            details=exc.details,
        )
        _ = write_result(output_dir, failure_result)
        return _tier_to_exit_code(exc.tier)
    except Exception as exc:
        processing_time = time.perf_counter() - start_ts
        logger.exception("Unexpected error in %s: %s", MODULE_NAME, exc)
        failure_result = _build_failure_result(
            manifest=manifest,
            run_id=run_id,
            processing_time=processing_time,
            code="TTS_UNEXPECTED",
            tier="unrecoverable",
            message=f"Unexpected error: {exc}",
            details={"error_type": type(exc).__name__},
        )
        _ = write_result(output_dir, failure_result)
        return EXIT_UNRECOVERABLE


async def _execute(
    *, manifest: JsonDict, output_dir: Path, run_id: str, resume: bool, logger: logging.Logger
) -> JsonDict:
    _validate_manifest_contract(manifest)
    _ensure_ffmpeg_available()

    attempt = _as_int(manifest.get("attempt"), default=1)
    params = _as_dict(manifest.get("params"))
    inputs = _as_inputs(manifest.get("inputs"))
    inputs_hash = _manifest_inputs_hash(manifest)

    voiceover_language = _as_str(params.get("language"), default="en")

    voice_presets_module = importlib.import_module("lib.voice_presets")
    get_default_voice = cast(
        Callable[[str], str], getattr(voice_presets_module, "get_default_voice")
    )
    voice_matches_language_fn = cast(
        Callable[[str, str], bool], getattr(voice_presets_module, "voice_matches_language")
    )
    zh_cpm_to_wpm_factor = cast(float, getattr(voice_presets_module, "ZH_CPM_TO_WPM_FACTOR"))

    raw_voice = _as_str(params.get("voice"), default="")
    if not raw_voice or raw_voice == "auto":
        voice = get_default_voice(voiceover_language)
    else:
        voice = raw_voice
    rate = _as_str(params.get("rate"), default="+0%")
    pitch = _as_str(params.get("pitch"), default="+0Hz")
    volume = _as_str(params.get("volume"), default="+0%")
    target_lufs = _as_float(params.get("target_loudness_lufs"), default=-16.0)
    output_sample_rate = _as_int(params.get("output_sample_rate"), default=24000)
    output_channels = _as_int(params.get("output_channels"), default=1)
    max_retries = max(0, _as_int(params.get("max_retries"), default=5))
    pause_sec = max(0.0, _as_float(params.get("segment_pause_ms"), default=600.0) / 1000.0)

    input_item = _find_script_segments_input(inputs)
    script_segments_path = _resolve_input_path(_as_str(input_item.get("path"), default=""))
    _ensure_input_exists(path=script_segments_path, role="script_segments")
    _ensure_sha_if_present(item=input_item, path=script_segments_path)

    script_segments_data = _load_json_object(script_segments_path)
    _validate_script_segments_contract(script_segments_data)
    segments = _extract_segments(script_segments_data)
    if not segments:
        raise TTSFailure(
            code="TTS_INVALID_INPUT",
            tier="unrecoverable",
            message="Script segments validation failed: segments is empty",
            details={"validation_error": "segments must contain at least one item"},
        )

    synth_module = importlib.import_module("lib.synthesizer")
    create_synthesizer = cast(
        Callable[[str], _SynthesizerBase], getattr(synth_module, "create_synthesizer")
    )
    list_available_voices = cast(
        Callable[[], Awaitable[list[str]]], getattr(synth_module, "list_available_voices")
    )

    is_test_voice_fn = cast(Callable[[str], bool], getattr(synth_module, "is_test_voice"))
    if not is_test_voice_fn(voice):
        available_voices = await list_available_voices()
        if voice not in available_voices:
            sample = available_voices[:10]
            raise TTSFailure(
                code="TTS_INVALID_VOICE",
                tier="unrecoverable",
                message=f"Voice '{voice}' not found in available voices",
                details={"voice": voice, "available_sample": sample},
            )

    synthesizer = create_synthesizer(voice)

    timestamps_module = importlib.import_module("lib.timestamps")
    aggregate_word_boundaries = cast(
        Callable[..., list[JsonDict]],
        getattr(timestamps_module, "aggregate_word_boundaries"),
    )
    remap_timestamps_global = cast(
        Callable[[list[list[JsonDict]], list[float], float], list[JsonDict]],
        getattr(timestamps_module, "remap_timestamps_global"),
    )

    normalizer_module = importlib.import_module("lib.normalizer")
    measure_loudness = cast(
        Callable[[Path, float], dict[str, float]], getattr(normalizer_module, "measure_loudness")
    )
    normalize_loudness = cast(
        _NormalizeLoudnessCallable,
        getattr(normalizer_module, "normalize_loudness"),
    )
    is_silent = cast(
        Callable[[dict[str, float]], bool],
        getattr(normalizer_module, "is_silent"),
    )

    segments_dir = output_dir / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    params_fingerprint = _params_fingerprint(
        voice=voice,
        rate=rate,
        pitch=pitch,
        volume=volume,
        target_loudness_lufs=target_lufs,
        output_sample_rate=output_sample_rate,
        output_channels=output_channels,
    )

    reports: list[JsonDict] = []
    segment_durations: list[float] = []
    segment_sentences_local: list[list[JsonDict]] = []
    total_retries = 0

    for idx, segment in enumerate(segments):
        segment_id = _as_str(segment.get("id"), default=f"seg_{idx + 1:03d}")
        text = _as_str(segment.get("text"), default="").strip()
        voiceability = _extract_voiceability(segment)
        hard_words = cast(list[str], voiceability["hard_words"])
        pronunciation_notes = cast(dict[str, str], voiceability["pronunciation_notes"])
        source_text_anomalies = _detect_source_text_anomalies(
            text=text,
            hard_words=hard_words,
        )
        tts_text, pronunciation_aliases = _prepare_tts_text(
            text=text,
            pronunciation_notes=pronunciation_notes,
        )
        word_count = _as_int(segment.get("word_count"), default=max(1, len(text.split())))
        if word_count <= 0:
            word_count = max(1, len(text.split()))

        mp3_path = segments_dir / f"{segment_id}.mp3"
        wav_path = segments_dir / f"{segment_id}.wav"
        timestamps_path = segments_dir / f"{segment_id}.timestamps.json"
        meta_path = segments_dir / f"{segment_id}.meta.json"

        resumed = False
        retry_count = 0
        segment_status = "ok"
        word_boundaries: list[JsonDict] = []
        sentences_local: list[JsonDict] = []
        mp3_rel: str | None = f"segments/{segment_id}.mp3"

        if resume and _segment_resumable(
            wav_path=wav_path,
            timestamps_path=timestamps_path,
            meta_path=meta_path,
            params_fingerprint=params_fingerprint,
        ):
            resumed = True
            logger.info("Resume hit: %s", segment_id)
            sentences_local = _load_timestamps_sentences(timestamps_path)
            meta_data = _load_json_object(meta_path)
            retry_count = _as_int(meta_data.get("retry_count"), default=0)
            segment_status = _as_str(meta_data.get("segment_status"), default="ok")
            mp3_saved = bool(meta_data.get("mp3_saved", False))
            if not mp3_saved:
                mp3_rel = None
            word_boundary_count = _as_int(meta_data.get("word_boundary_count"), default=0)
            duration_sec = _probe_audio_duration(wav_path)
            wpm = _compute_wpm(word_count=word_count, duration_sec=duration_sec)
            wpm_in_range = 120.0 <= wpm <= 190.0
            reasons = _build_needs_review_reasons(
                segment_status=segment_status,
                wpm_in_range=wpm_in_range,
                has_word_boundaries=word_boundary_count > 0,
                is_dummy=(voice == "dummy"),
                has_source_text_anomalies=bool(source_text_anomalies),
            )
            needs_review = len(reasons) > 0

            segment_durations.append(duration_sec)
            segment_sentences_local.append(sentences_local)
            total_retries += retry_count
            reports.append(
                {
                    "id": segment_id,
                    "index": idx,
                    "segment_status": segment_status,
                    "text_length_chars": len(text),
                    "word_count": word_count,
                    "audio_duration_sec": round(duration_sec, 3),
                    "wpm": round(wpm, 3),
                    "wpm_in_range": wpm_in_range,
                    "retry_count": retry_count,
                    "word_boundary_count": word_boundary_count,
                    "needs_review": needs_review,
                    "needs_review_reasons": reasons,
                    "pronunciation_aliases": pronunciation_aliases,
                    "source_text_anomalies": source_text_anomalies,
                    "mp3_path": mp3_rel,
                    "wav_path": f"segments/{segment_id}.wav",
                    "timestamps_path": f"segments/{segment_id}.timestamps.json",
                    "resumed": resumed,
                }
            )
            continue

        if voice == "dummy":
            estimated_duration_sec = _estimate_dummy_duration(word_count)
            _generate_silence_wav(
                output_path=wav_path,
                duration_sec=estimated_duration_sec,
                sample_rate=output_sample_rate,
                channels=output_channels,
            )
            duration_sec = _probe_audio_duration(wav_path)
            sentences_local = aggregate_word_boundaries(
                text, [], duration_sec, spoken_text=tts_text
            )
            _write_json(timestamps_path, {"segment_id": segment_id, "sentences": sentences_local})
            _write_json(
                meta_path,
                {
                    "params_fingerprint": params_fingerprint,
                    "completed_at": _now_iso(),
                    "segment_status": "ok",
                    "retry_count": 0,
                    "word_boundary_count": 0,
                    "mp3_saved": False,
                },
            )
            segment_status = "ok"
            mp3_rel = None
        else:
            synth_ok = False
            last_error = ""
            audio_bytes = b""
            for attempt_index in range(max_retries + 1):
                try:
                    audio_bytes, word_boundaries = await synthesizer.synthesize(
                        text=tts_text,
                        voice=voice,
                        rate=rate,
                        pitch=pitch,
                        volume=volume,
                    )
                    if not audio_bytes:
                        raise RuntimeError("empty audio bytes")
                    _ = mp3_path.write_bytes(audio_bytes)
                    _transcode_mp3_to_wav(
                        input_path=mp3_path,
                        output_path=wav_path,
                        sample_rate=output_sample_rate,
                        channels=output_channels,
                    )
                    synth_ok = True
                    retry_count = attempt_index
                    break
                except Exception as exc:  # noqa: BLE001
                    retry_count = attempt_index
                    last_error = str(exc)
                    if attempt_index >= max_retries:
                        break
                    backoff_sec = float(1 << (attempt_index + 1))
                    await asyncio.sleep(backoff_sec)

            if not synth_ok:
                logger.warning("Segment %s fallback to placeholder: %s", segment_id, last_error)
                segment_status = "placeholder"
                duration_sec_placeholder = _estimate_dummy_duration(word_count)
                _generate_silence_wav(
                    output_path=wav_path,
                    duration_sec=duration_sec_placeholder,
                    sample_rate=output_sample_rate,
                    channels=output_channels,
                )
                sentences_local = aggregate_word_boundaries(
                    text,
                    [],
                    duration_sec_placeholder,
                    spoken_text=tts_text,
                )
                _write_json(
                    timestamps_path, {"segment_id": segment_id, "sentences": sentences_local}
                )
                _write_json(
                    meta_path,
                    {
                        "params_fingerprint": params_fingerprint,
                        "completed_at": _now_iso(),
                        "segment_status": "placeholder",
                        "retry_count": retry_count,
                        "word_boundary_count": 0,
                        "mp3_saved": False,
                    },
                )
                mp3_rel = None
            else:
                duration_sec_actual = _probe_audio_duration(wav_path)
                sentences_local = aggregate_word_boundaries(
                    text,
                    word_boundaries,
                    duration_sec_actual,
                    spoken_text=tts_text,
                )
                _write_json(
                    timestamps_path, {"segment_id": segment_id, "sentences": sentences_local}
                )
                _write_json(
                    meta_path,
                    {
                        "params_fingerprint": params_fingerprint,
                        "completed_at": _now_iso(),
                        "segment_status": "ok",
                        "retry_count": retry_count,
                        "word_boundary_count": len(word_boundaries),
                        "mp3_saved": True,
                    },
                )
                segment_status = "ok"

        duration_sec = _probe_audio_duration(wav_path)
        wpm = _compute_wpm(word_count=word_count, duration_sec=duration_sec)
        wpm_in_range = 120.0 <= wpm <= 190.0
        has_word_boundaries = len(word_boundaries) > 0
        reasons = _build_needs_review_reasons(
            segment_status=segment_status,
            wpm_in_range=wpm_in_range,
            has_word_boundaries=has_word_boundaries,
            is_dummy=(voice == "dummy"),
            has_source_text_anomalies=bool(source_text_anomalies),
        )
        needs_review = len(reasons) > 0

        total_retries += retry_count
        segment_durations.append(duration_sec)
        segment_sentences_local.append(sentences_local)
        reports.append(
            {
                "id": segment_id,
                "index": idx,
                "segment_status": segment_status,
                "text_length_chars": len(text),
                "word_count": word_count,
                "audio_duration_sec": round(duration_sec, 3),
                "wpm": round(wpm, 3),
                "wpm_in_range": wpm_in_range,
                "retry_count": retry_count,
                "word_boundary_count": len(word_boundaries),
                "needs_review": needs_review,
                "needs_review_reasons": reasons,
                "pronunciation_aliases": pronunciation_aliases,
                "source_text_anomalies": source_text_anomalies,
                "mp3_path": mp3_rel,
                "wav_path": f"segments/{segment_id}.wav",
                "timestamps_path": f"segments/{segment_id}.timestamps.json",
            }
        )

    pause_path = segments_dir / "_pause.wav"
    if len(segments) > 1 and pause_sec > 0:
        _generate_silence_wav(
            output_path=pause_path,
            duration_sec=pause_sec,
            sample_rate=output_sample_rate,
            channels=output_channels,
        )

    concat_path = output_dir / "concat.txt"
    concat_lines: list[str] = []
    for idx, segment in enumerate(reports):
        wav_rel = _as_str(segment.get("wav_path"), default="")
        wav_abs = (output_dir / wav_rel).resolve()
        concat_lines.append(f"file '{wav_abs}'")
        if idx < len(reports) - 1 and pause_sec > 0:
            concat_lines.append(f"file '{pause_path.resolve()}'")
    _ = concat_path.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    voiceover_path = output_dir / "voiceover.wav"
    _concat_wavs(concat_path=concat_path, output_path=voiceover_path)

    loudness_before = measure_loudness(voiceover_path, target_lufs)
    if is_silent(loudness_before):
        logger.warning("Audio is silent, skipping loudnorm normalization")
        loudness_after = loudness_before
    else:
        normalize_loudness(
            voiceover_path,
            voiceover_path,
            target_lufs,
            loudness_before,
            output_sample_rate=output_sample_rate,
            output_channels=output_channels,
        )
        loudness_after = measure_loudness(voiceover_path, target_lufs)

    remapped = remap_timestamps_global(segment_sentences_local, segment_durations, pause_sec)
    timestamp_segments: list[JsonDict] = []
    total_wpm = 0.0
    wpm_count = 0

    for idx, item in enumerate(remapped):
        report = reports[idx]
        segment_id = _as_str(report.get("id"), default=f"seg_{idx + 1:03d}")
        word_count = _as_int(report.get("word_count"), default=0)
        duration_sec = _as_float(report.get("audio_duration_sec"), default=0.0)
        wpm = _as_float(report.get("wpm"), default=0.0)
        timestamp_segments.append(
            {
                "id": segment_id,
                "index": idx,
                "offset_sec": round(_as_float(item.get("offset_sec"), default=0.0), 3),
                "duration_sec": round(duration_sec, 3),
                "word_count": word_count,
                "wpm": round(wpm, 3),
                "sentences": cast(list[JsonDict], item.get("sentences", [])),
            }
        )
        total_wpm += wpm
        wpm_count += 1

    total_duration = _probe_audio_duration(voiceover_path)
    timestamps_payload: JsonDict = {
        "schema_version": "1.0",
        "total_segments": len(reports),
        "total_duration_sec": round(total_duration, 3),
        "segments": timestamp_segments,
    }
    timestamps_output_path = output_dir / "voiceover-timestamps.json"
    _write_json(timestamps_output_path, timestamps_payload)

    ok_segments = sum(1 for item in reports if item.get("segment_status") == "ok")
    placeholder_segments = [
        _as_str(item.get("id"), default="")
        for item in reports
        if item.get("segment_status") == "placeholder"
    ]
    placeholder_count = len(placeholder_segments)
    failed_count = sum(1 for item in reports if item.get("segment_status") == "failed")
    needs_review_count = sum(1 for item in reports if bool(item.get("needs_review", False)))
    source_text_anomaly_count = sum(
        1 for item in reports if bool(cast(list[object], item.get("source_text_anomalies", [])))
    )
    no_boundaries_count = sum(
        1
        for item in reports
        if _as_int(item.get("word_boundary_count"), default=0) == 0
        and item.get("segment_status") != "placeholder"
    )
    wpm_out_of_range_count = sum(1 for item in reports if not bool(item.get("wpm_in_range", True)))
    synthesis_rate_pct = round((float(ok_segments) / float(len(reports))) * 100.0, 3)
    avg_wpm = round(total_wpm / float(max(1, wpm_count)), 3)
    if voiceover_language == "zh":
        normalized_speech_rate = round(avg_wpm / zh_cpm_to_wpm_factor, 3)
    else:
        normalized_speech_rate = avg_wpm
    voice_language_match = voice_matches_language_fn(voice, voiceover_language)
    needs_review_any = needs_review_count > 0

    report_payload: JsonDict = {
        "schema_version": "1.0",
        "voice": voice,
        "rate": rate,
        "pitch": pitch,
        "total_segments": len(reports),
        "total_duration_sec": round(total_duration, 3),
        "loudness_overall_before_lufs": round(loudness_before["input_i"], 3),
        "loudness_overall_after_lufs": round(loudness_after["input_i"], 3),
        "synthesis_rate_pct": synthesis_rate_pct,
        "needs_review_any": needs_review_any,
        "segments": reports,
    }
    report_output_path = output_dir / "synthesis-report.json"
    _write_json(report_output_path, report_payload)

    outputs: list[JsonDict] = [
        {
            "role": "voiceover_audio",
            "path": "voiceover.wav",
            "sha256": file_sha256(voiceover_path),
        },
        {
            "role": "voiceover_timestamps",
            "path": "voiceover-timestamps.json",
            "sha256": file_sha256(timestamps_output_path),
        },
        {
            "role": "synthesis_report",
            "path": "synthesis-report.json",
            "sha256": file_sha256(report_output_path),
        },
    ]

    edge_tts_version = (
        "dummy" if voice == "dummy" else _package_version("edge-tts", default="unknown")
    )
    ffmpeg_version = _ffmpeg_tool_version("ffmpeg")
    ffprobe_version = _ffmpeg_tool_version("ffprobe")
    provenance: JsonDict = {
        "tool_versions": {
            "edge_tts": edge_tts_version,
            "ffmpeg": ffmpeg_version,
            "ffprobe": ffprobe_version,
        },
        "contracts_version": "1.0",
        "hostname": socket.gethostname(),
    }

    metrics: JsonDict = {
        "total_segments": len(reports),
        "segments_synthesized_ok": ok_segments,
        "segments_placeholder": placeholder_count,
        "segments_failed": failed_count,
        "synthesis_rate_pct": synthesis_rate_pct,
        "total_duration_sec": round(total_duration, 3),
        "avg_wpm": avg_wpm,
        "wpm_out_of_range_count": wpm_out_of_range_count,
        "segments_no_word_boundaries": no_boundaries_count,
        "total_retries": total_retries,
        "segments_needs_review": needs_review_count,
        "segments_source_text_anomalies": source_text_anomaly_count,
        "voice": voice,
        "voiceover_language": voiceover_language,
        "normalized_speech_rate": normalized_speech_rate,
        "voice_language_match": voice_language_match,
        "target_loudness_lufs": target_lufs,
        "loudness_overall_before_lufs": round(loudness_before["input_i"], 3),
        "loudness_overall_after_lufs": round(loudness_after["input_i"], 3),
        "processing_time_sec": 0.0,
    }

    if ok_segments == 0:
        raise TTSFailure(
            code="TTS_ALL_SEGMENTS_FAILED",
            tier="unrecoverable",
            message=f"All {len(reports)} segments are placeholders (no real synthesis)",
            details={
                "placeholder_segments": placeholder_segments,
                "ok_segments": 0,
                "outputs": outputs,
                "metrics": metrics,
                "provenance": provenance,
            },
        )

    if needs_review_count * 2 >= len(reports):
        raise TTSFailure(
            code="TTS_MAJORITY_FAILED",
            tier="degradable",
            message=f"{needs_review_count}/{len(reports)} segments need review (≥50%)",
            details={
                "needs_review_segments": [
                    _as_str(item.get("id"), default="")
                    for item in reports
                    if bool(item.get("needs_review", False))
                ],
                "total": len(reports),
                "outputs": outputs,
                "metrics": metrics,
                "provenance": provenance,
            },
        )

    result: JsonDict = {
        "schema_version": "1.0",
        "ok": True,
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "run_id": str(manifest.get("run_id", run_id)),
        "attempt": attempt,
        "inputs_hash": inputs_hash,
        "outputs": outputs,
        "metrics": metrics,
        "provenance": provenance,
        "error": None,
    }
    return result


def _validate_manifest_contract(manifest: JsonDict) -> None:
    if _as_str(manifest.get("module_name"), default="") != MODULE_NAME:
        raise TTSFailure(
            code="TTS_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest validation failed: module_name mismatch",
            details={"validation_error": f"module_name must be {MODULE_NAME}"},
        )
    roles = {_as_str(item.get("role"), default="") for item in _as_inputs(manifest.get("inputs"))}
    if "script_segments" not in roles:
        raise TTSFailure(
            code="TTS_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest validation failed: missing script_segments input",
            details={"validation_error": "inputs must include role=script_segments"},
        )


def _load_manifest(path: Path) -> JsonDict:
    if not path.exists() or not path.is_file():
        raise TTSFailure(
            code="TTS_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: Input manifest not found: {path}",
            details={"validation_error": "input-manifest missing"},
        )
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise TTSFailure(
            code="TTS_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest validation failed: manifest must be object",
            details={"validation_error": "input-manifest must be JSON object"},
        )
    manifest = cast(JsonDict, data)
    try:
        validate_manifest(manifest)
    except Exception as exc:  # noqa: BLE001
        raise TTSFailure(
            code="TTS_INVALID_MANIFEST",
            tier="unrecoverable",
            message=f"Manifest validation failed: {exc}",
            details={"validation_error": str(exc)},
        ) from exc
    return manifest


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


def _as_float(value: object, *, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _as_dict(value: object) -> JsonDict:
    if isinstance(value, dict):
        return cast(JsonDict, value)
    return {}


def _as_inputs(value: object) -> list[JsonDict]:
    if not isinstance(value, list):
        raise TTSFailure(
            code="TTS_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest validation failed: inputs must be array",
            details={"validation_error": "inputs must be array"},
        )
    result: list[JsonDict] = []
    for item in cast(list[object], value):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


def _manifest_inputs_hash(manifest: JsonDict) -> str:
    encoded = json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _build_failure_result(
    *,
    manifest: JsonDict,
    run_id: str,
    processing_time: float,
    code: str,
    tier: str,
    message: str,
    details: JsonDict,
) -> JsonDict:
    attempt = _as_int(manifest.get("attempt"), default=1)
    outputs = (
        cast(list[JsonDict], details.get("outputs", []))
        if isinstance(details.get("outputs"), list)
        else []
    )
    metrics = (
        cast(JsonDict, details.get("metrics", {}))
        if isinstance(details.get("metrics"), dict)
        else {}
    )
    provenance = (
        cast(JsonDict, details.get("provenance", {}))
        if isinstance(details.get("provenance"), dict)
        else {}
    )
    error_details = dict(details)
    _ = error_details.pop("outputs", None)
    _ = error_details.pop("metrics", None)
    _ = error_details.pop("provenance", None)

    return {
        "schema_version": "1.0",
        "ok": False,
        "module_name": str(manifest.get("module_name", MODULE_NAME)),
        "module_version": str(manifest.get("module_version", MODULE_VERSION)),
        "run_id": str(manifest.get("run_id", run_id)),
        "attempt": attempt,
        "inputs_hash": _manifest_inputs_hash(manifest) if manifest else "",
        "outputs": outputs,
        "metrics": metrics,
        "provenance": provenance,
        "error": {
            "code": code,
            "tier": tier,
            "message": message,
            "details": error_details,
        },
        "processing_time_sec": round(processing_time, 3),
    }


def _tier_to_exit_code(tier: str) -> int:
    if tier == "degradable":
        return EXIT_DEGRADED
    return EXIT_UNRECOVERABLE


def _build_logger(*, run_id: str) -> logging.Logger:
    logger = get_logger(MODULE_NAME)
    log_dir = get_run_dir(run_id) / "logs" / MODULE_NAME
    log_dir.mkdir(parents=True, exist_ok=True)
    file_path = log_dir / "run.log"
    if not _has_file_handler(logger, file_path):
        handler = logging.FileHandler(file_path, encoding="utf-8")
        formatter = logging.Formatter("[%(asctime)s] %(name)s %(levelname)s: %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


def _has_file_handler(logger: logging.Logger, file_path: Path) -> bool:
    target = str(file_path)
    for handler in logger.handlers:
        if isinstance(handler, logging.FileHandler) and handler.baseFilename == target:
            return True
    return False


def _find_script_segments_input(inputs: list[JsonDict]) -> JsonDict:
    for item in inputs:
        if item.get("role") == "script_segments":
            path = item.get("path")
            if isinstance(path, str) and path:
                return item
            break
    raise TTSFailure(
        code="TTS_INVALID_MANIFEST",
        tier="unrecoverable",
        message="Manifest validation failed: missing script_segments path",
        details={"validation_error": "role=script_segments must include non-empty path"},
    )


def _resolve_input_path(path_text: str) -> Path:
    path = Path(path_text).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (PROJECT_ROOT / path).resolve()


def _ensure_input_exists(*, path: Path, role: str) -> None:
    if not path.exists() or not path.is_file():
        raise TTSFailure(
            code="TTS_FILE_NOT_FOUND",
            tier="unrecoverable",
            message=f"Input file not found: {path}",
            details={"role": role, "path": str(path)},
        )


def _ensure_sha_if_present(*, item: JsonDict, path: Path) -> None:
    expected = item.get("sha256")
    if not isinstance(expected, str) or not expected:
        return
    actual = file_sha256(path)
    if actual != expected:
        raise TTSFailure(
            code="TTS_INVALID_MANIFEST",
            tier="unrecoverable",
            message="Manifest validation failed: sha256 mismatch",
            details={"validation_error": f"sha256 mismatch for {path}"},
        )


def _load_json_object(path: Path) -> JsonDict:
    with path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise TTSFailure(
            code="TTS_INVALID_INPUT",
            tier="unrecoverable",
            message="Script segments validation failed: payload must be object",
            details={"validation_error": f"{path} must be JSON object"},
        )
    return cast(JsonDict, data)


def _validate_script_segments_contract(payload: JsonDict) -> None:
    schema_path = PROJECT_ROOT / "contracts" / "script-segments.schema.json"
    with schema_path.open("r", encoding="utf-8") as f:
        schema_data = cast(object, json.load(f))
    module = importlib.import_module("jsonschema")
    validator_factory = cast(Callable[[object], object], getattr(module, "Draft202012Validator"))
    validator = validator_factory(schema_data)
    iter_errors = cast(Callable[[object], Iterable[object]], getattr(validator, "iter_errors"))
    errors = sorted(list(iter_errors(payload)), key=lambda item: str(getattr(item, "path", "")))
    if errors:
        first = errors[0]
        msg = str(getattr(first, "message", "unknown validation error"))
        raise TTSFailure(
            code="TTS_INVALID_INPUT",
            tier="unrecoverable",
            message=f"Script segments validation failed: {msg}",
            details={"validation_error": msg},
        )


def _extract_segments(payload: JsonDict) -> list[JsonDict]:
    raw = payload.get("segments")
    if not isinstance(raw, list):
        return []
    result: list[JsonDict] = []
    for item in cast(list[object], raw):
        if isinstance(item, dict):
            result.append(cast(JsonDict, item))
    return result


def _write_json(path: Path, payload: JsonDict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        _ = f.write("\n")


def _params_fingerprint(
    *,
    voice: str,
    rate: str,
    pitch: str,
    volume: str,
    target_loudness_lufs: float,
    output_sample_rate: int,
    output_channels: int,
) -> str:
    raw = (
        voice
        + rate
        + pitch
        + volume
        + str(target_loudness_lufs)
        + str(output_sample_rate)
        + str(output_channels)
    )
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _segment_resumable(
    *, wav_path: Path, timestamps_path: Path, meta_path: Path, params_fingerprint: str
) -> bool:
    if not wav_path.exists() or not timestamps_path.exists() or not meta_path.exists():
        return False
    if not _probe_audio_has_stream(wav_path):
        return False
    try:
        meta = _load_json_object(meta_path)
    except TTSFailure:
        return False
    return _as_str(meta.get("params_fingerprint"), default="") == params_fingerprint


def _load_timestamps_sentences(path: Path) -> list[JsonDict]:
    payload = _load_json_object(path)
    raw_sentences = payload.get("sentences")
    if not isinstance(raw_sentences, list):
        return []
    items: list[JsonDict] = []
    for item in cast(list[object], raw_sentences):
        if isinstance(item, dict):
            items.append(cast(JsonDict, item))
    return items


def _probe_audio_has_stream(path: Path) -> bool:
    try:
        _ = _probe_audio_duration(path)
        return True
    except TTSFailure:
        return False


def _probe_audio_duration(path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(path),
    ]
    completed = _run_command(cmd)
    if completed.returncode != 0:
        raise TTSFailure(
            code="TTS_INVALID_INPUT",
            tier="unrecoverable",
            message=f"Script segments validation failed: ffprobe failed for {path}",
            details={"validation_error": completed.stderr.strip()},
        )
    try:
        payload = cast(object, json.loads(completed.stdout))
    except json.JSONDecodeError as exc:
        raise TTSFailure(
            code="TTS_INVALID_INPUT",
            tier="unrecoverable",
            message=f"Script segments validation failed: ffprobe output parse failed for {path}",
            details={"validation_error": str(exc)},
        ) from exc

    if not isinstance(payload, dict):
        raise TTSFailure(
            code="TTS_INVALID_INPUT",
            tier="unrecoverable",
            message=f"Script segments validation failed: ffprobe output invalid for {path}",
            details={"validation_error": "ffprobe result must be object"},
        )

    payload_dict = cast(JsonDict, payload)
    streams_raw = payload_dict.get("streams")
    has_audio_stream = False
    if isinstance(streams_raw, list):
        for item_raw in cast(list[object], streams_raw):
            if not isinstance(item_raw, dict):
                continue
            item = cast(JsonDict, item_raw)
            if item.get("codec_type") == "audio":
                has_audio_stream = True
                break
    if not has_audio_stream:
        raise TTSFailure(
            code="TTS_INVALID_INPUT",
            tier="unrecoverable",
            message=f"Script segments validation failed: no audio stream in {path}",
            details={"validation_error": "ffprobe streams missing audio"},
        )

    format_data_raw = payload_dict.get("format")
    if isinstance(format_data_raw, dict):
        format_data = cast(JsonDict, format_data_raw)
        duration_val = format_data.get("duration")
        duration = _as_float(duration_val, default=0.0)
        if duration > 0:
            return duration
    return 0.0


def _transcode_mp3_to_wav(
    *, input_path: Path, output_path: Path, sample_rate: int, channels: int
) -> None:
    cmd = [
        "ffmpeg",
        "-i",
        str(input_path),
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        "-y",
        str(output_path),
    ]
    completed = _run_command(cmd)
    if completed.returncode != 0:
        raise RuntimeError(f"mp3 to wav failed: {completed.stderr.strip()}")


def _generate_silence_wav(
    *, output_path: Path, duration_sec: float, sample_rate: int, channels: int
) -> None:
    channel_layout = "mono" if channels == 1 else "stereo"
    # Use anoisesrc at -40dBFS instead of anullsrc to produce measurable audio.
    # Pure silence (anullsrc) yields -inf LUFS which breaks downstream QC loudness
    # checks in 17-render (loudnorm cannot measure pure silence).
    cmd = [
        "ffmpeg",
        "-f",
        "lavfi",
        "-i",
        f"anoisesrc=r={sample_rate}:a=0.01:c=pink",
        "-af",
        f"aformat=channel_layouts={channel_layout}",
        "-t",
        str(max(0.0, duration_sec)),
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        "-y",
        str(output_path),
    ]
    completed = _run_command(cmd)
    if completed.returncode != 0:
        raise TTSFailure(
            code="TTS_INVALID_INPUT",
            tier="unrecoverable",
            message="Script segments validation failed: ffmpeg silence generation failed",
            details={"validation_error": completed.stderr.strip()},
        )


def _concat_wavs(*, concat_path: Path, output_path: Path) -> None:
    cmd = [
        "ffmpeg",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_path),
        "-c",
        "copy",
        "-y",
        str(output_path),
    ]
    completed = _run_command(cmd)
    if completed.returncode != 0:
        raise TTSFailure(
            code="TTS_INVALID_INPUT",
            tier="unrecoverable",
            message="Script segments validation failed: ffmpeg concat failed",
            details={"validation_error": completed.stderr.strip()},
        )


def _run_command(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(cmd, check=False, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise TTSFailure(
            code="TTS_FFMPEG_NOT_FOUND",
            tier="unrecoverable",
            message="FFmpeg not found in PATH",
            details={},
        ) from exc


def _compute_wpm(*, word_count: int, duration_sec: float) -> float:
    if duration_sec <= 0:
        return 0.0
    return float(word_count) / (duration_sec / 60.0)


def _build_needs_review_reasons(
    *,
    segment_status: str,
    wpm_in_range: bool,
    has_word_boundaries: bool,
    is_dummy: bool,
    has_source_text_anomalies: bool,
) -> list[str]:
    reasons: list[str] = []
    if segment_status == "placeholder":
        reasons.append("placeholder")
    if not wpm_in_range:
        reasons.append("wpm_out_of_range")
    if not is_dummy and not has_word_boundaries:
        reasons.append("no_word_boundaries")
    if has_source_text_anomalies:
        reasons.append("source_text_anomaly")
    return reasons


def _extract_voiceability(segment: JsonDict) -> dict[str, object]:
    voiceability = segment.get("voiceability")
    if not isinstance(voiceability, dict):
        return {"hard_words": [], "pronunciation_notes": {}}

    hard_words = [
        item.strip()
        for item in cast(list[object], voiceability.get("hard_words", []))
        if isinstance(item, str) and item.strip()
    ]
    raw_notes = voiceability.get("pronunciation_notes")
    pronunciation_notes: dict[str, str] = {}
    if isinstance(raw_notes, dict):
        for key, value in cast(dict[object, object], raw_notes).items():
            if isinstance(key, str) and isinstance(value, str) and key.strip() and value.strip():
                pronunciation_notes[key.strip()] = value.strip()
    return {"hard_words": hard_words, "pronunciation_notes": pronunciation_notes}


def _prepare_tts_text(
    *, text: str, pronunciation_notes: dict[str, str]
) -> tuple[str, list[JsonDict]]:
    spoken_text = text
    aliases: list[JsonDict] = []
    for source, alias in sorted(
        pronunciation_notes.items(), key=lambda item: len(item[0]), reverse=True
    ):
        if source == alias:
            continue
        updated_text, count = _replace_term(spoken_text, source=source, replacement=alias)
        if count <= 0:
            continue
        spoken_text = updated_text
        aliases.append({"source": source, "alias": alias, "count": count})
    return spoken_text, aliases


def _replace_term(text: str, *, source: str, replacement: str) -> tuple[str, int]:
    if not source or not replacement:
        return text, 0
    if _contains_cjk(source):
        count = text.count(source)
        return text.replace(source, replacement), count
    pattern = re.compile(rf"\b{re.escape(source)}\b")
    return pattern.subn(replacement, text)


def _contains_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _detect_source_text_anomalies(*, text: str, hard_words: list[str]) -> list[str]:
    _ = text
    _ = hard_words
    return []


def _estimate_dummy_duration(word_count: int) -> float:
    if word_count <= 0:
        return 0.4
    return max(0.4, (float(word_count) / 150.0) * 60.0)


def _clean_outputs(output_dir: Path) -> None:
    for file_name in (
        "result.json",
        "voiceover.wav",
        "voiceover-timestamps.json",
        "synthesis-report.json",
        "concat.txt",
    ):
        target = output_dir / file_name
        if target.exists():
            target.unlink()
    segments_dir = output_dir / "segments"
    if segments_dir.exists() and segments_dir.is_dir():
        shutil.rmtree(segments_dir)


def _ensure_ffmpeg_available() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        try:
            completed = subprocess.run(
                [tool, "-version"], check=False, capture_output=True, text=True
            )
        except FileNotFoundError as exc:
            raise TTSFailure(
                code="TTS_FFMPEG_NOT_FOUND",
                tier="unrecoverable",
                message="FFmpeg not found in PATH",
                details={},
            ) from exc
        if completed.returncode != 0:
            raise TTSFailure(
                code="TTS_FFMPEG_NOT_FOUND",
                tier="unrecoverable",
                message="FFmpeg not found in PATH",
                details={},
            )


def _ffmpeg_tool_version(tool: str) -> str:
    completed = subprocess.run([tool, "-version"], check=False, capture_output=True, text=True)
    first_line = completed.stdout.splitlines()[0] if completed.stdout else ""
    return first_line.strip() or "unknown"


def _package_version(package_name: str, *, default: str) -> str:
    try:
        metadata = importlib.import_module("importlib.metadata")
        version_fn = cast(Callable[[str], str], getattr(metadata, "version"))
        return version_fn(package_name)
    except Exception:  # noqa: BLE001
        return default


def _now_iso() -> str:
    return datetime.now(tz=UTC).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    raise SystemExit(main())
