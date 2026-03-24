from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Callable, cast
from unittest.mock import patch

MODULE_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = MODULE_ROOT.parent.parent


def _load_run_module() -> object:
    for name in list(sys.modules):
        if name == "lib" or name.startswith("lib."):
            del sys.modules[name]

    sys.path.insert(0, str(PROJECT_ROOT))
    sys.path.insert(0, str(MODULE_ROOT))
    try:
        spec = importlib.util.spec_from_file_location("editing_run", MODULE_ROOT / "run.py")
        if spec is None or spec.loader is None:
            raise ImportError("Cannot load editing rhythm run module")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        _ = sys.path.pop(0)
        _ = sys.path.pop(0)


_run = _load_run_module()
compute_inputs_hash = cast(
    Callable[[dict[str, object]], str], getattr(_run, "_compute_inputs_hash")
)
execute = cast(Callable[..., dict[str, object]], getattr(_run, "_execute"))


class TestResumeHash(unittest.TestCase):
    def test_inputs_hash_changes_when_input_file_changes_without_manifest_sha(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir) / "shot-plan.json"
            _ = temp_path.write_text('{"value": 1}\n', encoding="utf-8")

            manifest: dict[str, object] = {
                "module_name": "11-editing-rhythm",
                "module_version": "0.1.0",
                "params": {"cut_offset_sec": 0.3},
                "inputs": [
                    {
                        "role": "shot_plan",
                        "path": str(temp_path),
                    }
                ],
            }

            hash_before = compute_inputs_hash(manifest)
            _ = temp_path.write_text('{"value": 2}\n', encoding="utf-8")
            hash_after = compute_inputs_hash(manifest)

            self.assertNotEqual(hash_before, hash_after)


class TestStructuralContinuityOutputs(unittest.TestCase):
    def test_execute_surfaces_structural_continuity_in_report_and_result_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            output_dir = temp_root / "out"
            output_dir.mkdir(parents=True, exist_ok=True)

            manifest: dict[str, object] = {
                "module_name": "11-editing-rhythm",
                "module_version": "0.1.0",
                "run_id": "run_test_001",
                "attempt": 1,
                "params": {},
                "inputs": [
                    {"role": "voiceover_timestamps", "path": str(temp_root / "voiceover.json")},
                    {"role": "script_segments", "path": str(temp_root / "script.json")},
                    {"role": "scene_index", "path": str(temp_root / "scene.json")},
                    {"role": "proxy_video", "path": str(temp_root / "proxy.mp4")},
                    {"role": "beat_sheet", "path": str(temp_root / "beat.json")},
                    {"role": "shot_plan", "path": str(temp_root / "shot-plan.json")},
                ],
            }

            structural_continuity = {
                "transition_bridge_gap_sec": 12.0,
                "source_jump_p95_sec": 18.5,
                "jump_outlier_count": 1,
                "pacing_run_length_max": 4,
                "duration_variance_by_chapter": [{"chapter_id": "ch_001", "variance_sec": 0.82}],
                "duration_variance_by_chapter_max": 0.82,
                "keybeat_literal_alignment_rate": 75.0,
                "ending_sequence_closure_score": 0.8,
                "chapter_boundaries": [
                    {
                        "from_chapter_id": "ch_001",
                        "to_chapter_id": "ch_002",
                        "transition_type": "dissolve",
                        "source_jump_sec": 12.0,
                        "timeline_gap_sec": 0.0,
                    }
                ],
            }

            rhythm_metrics = {
                "per_chapter": [],
                "global_avg_shot_duration_sec": 2.5,
                "rhythm_variation_rate": 0.2,
                "max_consecutive_same_duration": 3,
                "structural_continuity": structural_continuity,
            }
            source_metrics = {
                "source_coverage_sec": 80.0,
                "source_coverage_pct": 66.667,
                "max_source_gap_sec": 18.5,
                "leading_source_gap_sec": 0.0,
                "trailing_source_gap_sec": 4.0,
                "source_end_sec": 96.0,
                "effective_total_duration_sec": 100.0,
            }

            voiceover_data = {
                "audio_path": str(temp_root / "voice.wav"),
                "total_duration_sec": 10.0,
                "segments": [
                    {"id": "seg_001", "index": 0, "offset_sec": 0.0, "duration_sec": 5.0},
                    {"id": "seg_002", "index": 1, "offset_sec": 5.0, "duration_sec": 5.0},
                ],
            }
            script_data = {
                "segments": [
                    {"id": "seg_001", "index": 0, "text": "A"},
                    {"id": "seg_002", "index": 1, "text": "B"},
                ]
            }
            scene_data = {"sequences": [{"id": "seq_001", "start_sec": 0.0, "end_sec": 100.0}]}
            beat_data = {
                "chapters": [
                    {
                        "chapter_id": "ch_001",
                        "chapter_label": "Opening",
                        "emotion_arc": "neutral",
                        "segment_ids": ["seg_001", "seg_002"],
                    }
                ]
            }
            shot_plan_data = {"assignments": []}

            (temp_root / "proxy.mp4").write_bytes(b"fake")

            logger = cast(object, getattr(_run, "_build_logger")(run_id="run_test_001"))

            with (
                patch.object(_run, "_validate_manifest_contract"),
                patch.object(_run, "_probe_duration", return_value=100.0),
                patch.object(
                    _run,
                    "_load_json_file",
                    side_effect=[
                        voiceover_data,
                        script_data,
                        scene_data,
                        beat_data,
                        shot_plan_data,
                    ],
                ),
                patch.object(_run, "_ensure_input_exists"),
                patch.object(_run, "_ensure_sha_if_present"),
                patch.object(
                    _run,
                    "map_segments_to_chapters",
                    return_value=(
                        [
                            {
                                "chapter_id": "ch_001",
                                "chapter_label": "Opening",
                                "emotion_arc": "neutral",
                                "segment_ids": ["seg_001", "seg_002"],
                                "shots": [],
                            }
                        ],
                        False,
                    ),
                ),
                patch.object(_run, "apply_shot_plan_to_chapters"),
                patch.object(
                    _run,
                    "build_narration_track",
                    return_value=[
                        {"narration_anchor": "seg_001", "timeline_start": 0.0, "timeline_end": 5.0},
                        {
                            "narration_anchor": "seg_002",
                            "timeline_start": 5.0,
                            "timeline_end": 10.0,
                        },
                    ],
                ),
                patch.object(
                    _run,
                    "build_video_track",
                    return_value=[
                        {
                            "track_id": "video",
                            "clip_ref": "proxy.mp4",
                            "in_point": 0.0,
                            "out_point": 5.0,
                            "timeline_start": 0.0,
                            "timeline_end": 5.0,
                            "transition": {"type": "cut", "duration": 0.0},
                            "narration_anchor": "seg_001",
                            "chapter_id": "ch_001",
                            "volume_db": -100.0,
                        },
                        {
                            "track_id": "video",
                            "clip_ref": "proxy.mp4",
                            "in_point": 5.0,
                            "out_point": 10.0,
                            "timeline_start": 5.0,
                            "timeline_end": 10.0,
                            "transition": {"type": "fade_out", "duration": 0.3},
                            "narration_anchor": "seg_002",
                            "chapter_id": "ch_001",
                            "volume_db": -100.0,
                        },
                    ],
                ),
                patch.object(_run, "fill_video_gaps", return_value=0),
                patch.object(_run, "enforce_monotonic_source", return_value=0),
                patch.object(_run, "clamp_clips_to_narration", return_value=0),
                patch.object(_run, "split_long_clips", return_value=0),
                patch.object(_run, "apply_rhythm_adjustments", return_value=([], False)),
                patch.object(_run, "assign_transitions"),
                patch.object(_run, "clamp_source_to_narrative_end", return_value=0),
                patch.object(
                    _run,
                    "validate_edl",
                    return_value=(
                        {
                            "segments_covered": 2,
                            "overlaps": 0,
                            "source_overlaps": 0,
                            "gaps_over_2s": 0,
                        },
                        [],
                        False,
                        False,
                    ),
                ),
                patch.object(_run, "compute_source_coverage_metrics", return_value=source_metrics),
                patch.object(_run, "compute_rhythm_metrics", return_value=rhythm_metrics),
            ):
                result = execute(
                    manifest=manifest,
                    output_dir=output_dir,
                    run_id="run_test_001",
                    resume=False,
                    logger=logger,
                )

            rhythm_report = json.loads(
                (output_dir / "rhythm-report.json").read_text(encoding="utf-8")
            )
            structural = rhythm_report["metrics"]["structural_continuity"]

            self.assertEqual(structural["transition_bridge_gap_sec"], 12.0)
            self.assertEqual(structural["source_jump_p95_sec"], 18.5)
            self.assertEqual(structural["pacing_run_length_max"], 4)
            self.assertEqual(structural["ending_sequence_closure_score"], 0.8)

            result_dict = cast(dict[str, object], result)
            metrics = cast(dict[str, object], result_dict["metrics"])
            self.assertEqual(metrics["transition_bridge_gap_sec"], 12.0)
            self.assertEqual(metrics["source_jump_p95_sec"], 18.5)
            self.assertEqual(metrics["source_overlaps"], 0)
            self.assertEqual(metrics["jump_outlier_count"], 1)
            self.assertEqual(metrics["pacing_run_length_max"], 4)
            self.assertEqual(metrics["duration_variance_by_chapter_max"], 0.82)
            self.assertEqual(metrics["keybeat_literal_alignment_rate"], 75.0)
            self.assertEqual(metrics["ending_sequence_closure_score"], 0.8)


if __name__ == "__main__":
    _ = unittest.main()
