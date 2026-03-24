from __future__ import annotations

# Author: Jimi
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest

from movie_pipeline.jobctl.commands import JsonDict, cmd_checkpoint
from movie_pipeline.jobctl.evaluator import GateResult


def _make_p3_job_data(
    p3_status: str = "done",
    existing_gates: dict[str, object] | None = None,
) -> JsonDict:
    p3_stage: JsonDict = {
        "status": p3_status,
        "modules": cast(
            JsonDict,
            {
                "12-tts-voiceover": cast(JsonDict, {"status": "done", "attempt": 1}),
                "13-audio-design": cast(JsonDict, {"status": "done", "attempt": 1}),
                "09-shot-planning": cast(JsonDict, {"status": "done", "attempt": 1}),
                "10-shot-processing": cast(JsonDict, {"status": "done", "attempt": 1}),
                "11-editing-rhythm": cast(JsonDict, {"status": "done", "attempt": 1}),
                "14-subtitle-qc": cast(JsonDict, {"status": "done", "attempt": 1}),
            },
        ),
    }
    if existing_gates is not None:
        p3_stage["gates"] = cast(JsonDict, existing_gates)
    return cast(
        JsonDict,
        {
            "schema_version": "1.0",
            "run_id": "run_20260302_001",
            "movie": cast(JsonDict, {"path": "/tmp/m.mp4", "sha256": "a" * 64}),
            "created_at": "2026-03-02T00:00:00Z",
            "updated_at": "2026-03-02T00:00:00Z",
            "current_stage": "P3",
            "stages": cast(
                JsonDict,
                {
                    s: cast(JsonDict, {"status": "done", "modules": cast(JsonDict, {})})
                    for s in ["P0", "P1", "P2", "P4", "P5"]
                }
                | {"P3": p3_stage},
            ),
        },
    )


def _gate_result_dict(gate_id: str, status: str = "pass", gate_type: str = "soft") -> JsonDict:
    return cast(
        JsonDict,
        {
            "gate_id": gate_id,
            "type": gate_type,
            "quality": cast(
                JsonDict,
                {"status": status, "degraded": status == "soft_fail", "checks": cast(JsonDict, {})},
            ),
            "checked_at": "2026-03-02T12:00:00Z",
        },
    )


def _all_p3_prereqs_passed() -> dict[str, object]:
    return {
        gid: _gate_result_dict(gid, "pass")
        for gid in ("G-ShotPlan", "G-ShotProcess", "G-EditRhythm", "G-TTS", "G-Subtitle")
    }


def _make_gate_result(gate_id: str, stage: str, status: str, gate_type: str = "soft") -> GateResult:
    return GateResult(
        gate_id=gate_id,
        gate_type=gate_type,
        stage=stage,
        status=status,
        degraded=status == "soft_fail",
        checks=[],
        failed_checks=["c1"] if "fail" in status else [],
        warn_checks=[],
        checked_at="2026-03-02T12:00:00Z",
    )


class TestIntermediateGatePassDoesNotChangeStageStatus:
    def test_g_tts_pass_keeps_stage_status_unchanged(self) -> None:
        prereqs = _all_p3_prereqs_passed()
        del prereqs["G-TTS"]
        job_data = _make_p3_job_data(p3_status="done", existing_gates=prereqs)
        written: list[JsonDict] = []

        mock_result = _make_gate_result("G-TTS", "P3", "pass")

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.write_job",
                side_effect=lambda _r, d: written.append(d),
            ),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
            patch("movie_pipeline.jobctl.evaluator.evaluate_gate", return_value=mock_result),
            patch("movie_pipeline.jobctl.commands.get_artifacts_dir", return_value=Path("/tmp")),
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-TTS",
                    "stage": "P3",
                    "gate_type": "soft",
                    "sources": {},
                    "checks": [],
                    "description": "",
                },
            )()
            exit_code = cmd_checkpoint("run_20260302_001", "G-TTS")

        assert exit_code == 0
        p3 = cast(dict[str, JsonDict], written[0]["stages"])["P3"]
        assert p3["status"] == "done"
        assert "G-TTS" in cast(dict[str, object], p3["gates"])


class TestIntermediateGateHardFailImmediatelySetsFailed:
    def test_g_tts_hard_fail_sets_stage_failed(self) -> None:
        prereqs = _all_p3_prereqs_passed()
        del prereqs["G-TTS"]
        job_data = _make_p3_job_data(p3_status="done", existing_gates=prereqs)
        written: list[JsonDict] = []

        mock_result = _make_gate_result("G-TTS", "P3", "hard_fail", "hard")

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.write_job",
                side_effect=lambda _r, d: written.append(d),
            ),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
            patch("movie_pipeline.jobctl.evaluator.evaluate_gate", return_value=mock_result),
            patch("movie_pipeline.jobctl.commands.get_artifacts_dir", return_value=Path("/tmp")),
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-TTS",
                    "stage": "P3",
                    "gate_type": "hard",
                    "sources": {},
                    "checks": [],
                    "description": "",
                },
            )()
            exit_code = cmd_checkpoint("run_20260302_001", "G-TTS")

        assert exit_code == 1
        p3 = cast(dict[str, JsonDict], written[0]["stages"])["P3"]
        assert p3["status"] == "failed"


class TestStrictCheckpoint:
    def test_soft_fail_returns_exit_1_and_sets_stage_failed_in_strict_mode(self) -> None:
        prereqs = _all_p3_prereqs_passed()
        del prereqs["G-TTS"]
        job_data = _make_p3_job_data(p3_status="done", existing_gates=prereqs)
        written: list[JsonDict] = []

        mock_result = _make_gate_result("G-TTS", "P3", "soft_fail", "soft")

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.write_job",
                side_effect=lambda _r, d: written.append(d),
            ),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
            patch("movie_pipeline.jobctl.evaluator.evaluate_gate", return_value=mock_result),
            patch("movie_pipeline.jobctl.commands.get_artifacts_dir", return_value=Path("/tmp")),
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-TTS",
                    "stage": "P3",
                    "gate_type": "soft",
                    "sources": {},
                    "checks": [],
                    "description": "",
                },
            )()
            exit_code = cmd_checkpoint("run_20260302_001", "G-TTS", strict=True)

        assert exit_code == 1
        p3 = cast(dict[str, JsonDict], written[0]["stages"])["P3"]
        assert p3["status"] == "failed"

    def test_strict_checkpoint_blocks_after_prior_soft_fail(self) -> None:
        prereqs = _all_p3_prereqs_passed()
        prereqs["G-TTS"] = _gate_result_dict("G-TTS", "soft_fail", "soft")
        job_data = _make_p3_job_data(p3_status="failed", existing_gates=prereqs)

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-Produce",
                    "stage": "P3",
                    "gate_type": "soft",
                    "sources": {"s": type("S", (), {"module": "13-audio-design"})()},
                    "checks": [],
                    "description": "",
                },
            )()
            with pytest.raises(ValueError, match="strict checkpoint cannot proceed"):
                cmd_checkpoint("run_20260302_001", "G-Produce", strict=True)


class TestFinalGateSummarizes:
    def test_final_gate_summarizes_all_to_needs_review(self) -> None:
        prereqs = _all_p3_prereqs_passed()
        prereqs["G-Produce"] = _gate_result_dict("G-Produce", "pass")
        job_data = _make_p3_job_data(
            p3_status="done",
            existing_gates=prereqs,
        )
        written: list[JsonDict] = []
        mock_result = _make_gate_result("G-Subtitle", "P3", "pass", "soft")

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.write_job",
                side_effect=lambda _r, d: written.append(d),
            ),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
            patch("movie_pipeline.jobctl.evaluator.evaluate_gate", return_value=mock_result),
            patch("movie_pipeline.jobctl.commands.get_artifacts_dir", return_value=Path("/tmp")),
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-Subtitle",
                    "stage": "P3",
                    "gate_type": "soft",
                    "sources": {},
                    "checks": [],
                    "description": "",
                },
            )()
            exit_code = cmd_checkpoint("run_20260302_001", "G-Subtitle")

        assert exit_code == 0
        p3 = cast(dict[str, JsonDict], written[0]["stages"])["P3"]
        assert p3["status"] == "needs_review"


class TestCheckpointArtifactConsistency:
    def test_checkpoint_rejects_done_module_with_now_failed_result(self) -> None:
        job_data = _make_p3_job_data(p3_status="done", existing_gates={})
        p3 = cast(dict[str, JsonDict], job_data["stages"])["P3"]
        modules = cast(dict[str, JsonDict], p3["modules"])
        modules["09-shot-planning"]["result_path"] = "/tmp/09-result.json"

        def fake_read_result(_path: Path) -> JsonDict:
            return cast(
                JsonDict,
                {
                    "module_name": "09-shot-planning",
                    "ok": False,
                    "error": {"tier": "unrecoverable", "message": "manifest invalid"},
                },
            )

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.commands.read_result", side_effect=fake_read_result),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-ShotPlan",
                    "stage": "P3",
                    "gate_type": "hard",
                    "sources": {"s": type("S", (), {"module": "09-shot-planning"})()},
                    "checks": [],
                    "description": "",
                },
            )()
            with pytest.raises(ValueError, match="09-shot-planning result .* no longer successful"):
                cmd_checkpoint("run_20260302_001", "G-ShotPlan")

    def test_final_gate_blocked_when_prior_gate_hard_fail(self) -> None:
        prereqs = _all_p3_prereqs_passed()
        prereqs["G-TTS"] = _gate_result_dict("G-TTS", "hard_fail", "hard")
        job_data = _make_p3_job_data(
            p3_status="failed",
            existing_gates=prereqs,
        )

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-Produce",
                    "stage": "P3",
                    "gate_type": "soft",
                    "sources": {"s": type("S", (), {"module": "13-audio-design"})()},
                    "checks": [],
                    "description": "",
                },
            )()
            with pytest.raises(ValueError, match="hard_fail"):
                cmd_checkpoint("run_20260302_001", "G-Produce")


class TestPrerequisiteGateBlocking:
    def test_g_produce_blocked_when_g_tts_not_evaluated(self) -> None:
        prereqs = _all_p3_prereqs_passed()
        del prereqs["G-TTS"]
        job_data = _make_p3_job_data(p3_status="done", existing_gates=prereqs)

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-Produce",
                    "stage": "P3",
                    "gate_type": "soft",
                    "sources": {"s": type("S", (), {"module": "13-audio-design"})()},
                    "checks": [],
                    "description": "",
                },
            )()
            with pytest.raises(ValueError, match="Prerequisite gate G-TTS not yet evaluated"):
                cmd_checkpoint("run_20260302_001", "G-Produce")


class TestContentClassificationIntegration:
    def test_g_analysis_legacy_run_strips_04_requirements(self) -> None:
        job_data = cast(
            JsonDict,
            {
                "schema_version": "1.0",
                "run_id": "run_20260302_001",
                "movie": cast(JsonDict, {"path": "/tmp/m.mp4", "sha256": "a" * 64}),
                "created_at": "2026-03-02T00:00:00Z",
                "updated_at": "2026-03-02T00:00:00Z",
                "current_stage": "P1",
                "stages": cast(
                    JsonDict,
                    {
                        "P0": cast(JsonDict, {"status": "approved", "modules": cast(JsonDict, {})}),
                        "P1": cast(
                            JsonDict,
                            {
                                "status": "done",
                                "modules": cast(
                                    JsonDict,
                                    {
                                        "03-note-taking": cast(
                                            JsonDict,
                                            {"status": "done", "attempt": 1},
                                        )
                                    },
                                ),
                            },
                        ),
                        "P2": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                        "P3": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                        "P4": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                        "P5": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                    },
                ),
            },
        )

        mock_result = GateResult(
            gate_id="G-Analysis",
            gate_type="hard",
            stage="P1",
            status="pass",
            degraded=False,
            checks=[],
            failed_checks=[],
            warn_checks=[],
            checked_at="2026-03-02T12:00:00Z",
        )
        captured_gate: Any = None

        def fake_evaluate(gate: object, _artifacts: Path, overrides: object = None) -> GateResult:
            nonlocal captured_gate
            captured_gate = gate
            assert overrides is None
            return mock_result

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.commands.write_job"),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch("movie_pipeline.jobctl.commands.get_artifacts_dir", return_value=Path("/tmp")),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
            patch("movie_pipeline.jobctl.evaluator.evaluate_gate", side_effect=fake_evaluate),
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-Analysis",
                    "stage": "P1",
                    "gate_type": "hard",
                    "description": "",
                    "sources": {
                        "03-result": type(
                            "S", (), {"module": "03-note-taking", "file": "result.json"}
                        )(),
                        "04-result": type(
                            "S", (), {"module": "04-content-classifier", "file": "result.json"}
                        )(),
                    },
                    "checks": [
                        type(
                            "C",
                            (),
                            {
                                "id": "scene_count",
                                "source": "03-result",
                                "path": "metrics.sequence_count",
                                "op": "gte",
                                "expect": 3,
                                "severity": "error",
                                "description": "",
                            },
                        )(),
                        type(
                            "C",
                            (),
                            {
                                "id": "content_profile_generated",
                                "source": "04-result",
                                "path": "ok",
                                "op": "eq",
                                "expect": True,
                                "severity": "error",
                                "description": "",
                            },
                        )(),
                    ],
                },
            )()
            exit_code = cmd_checkpoint("run_20260302_001", "G-Analysis")

        assert exit_code == 0
        assert captured_gate is not None
        assert set(captured_gate.sources.keys()) == {"03-result"}
        assert [check.id for check in captured_gate.checks] == ["scene_count"]

    def test_g_analysis_feature_enabled_requires_04_module(self) -> None:
        job_data = cast(
            JsonDict,
            {
                "schema_version": "1.0",
                "run_id": "run_20260302_001",
                "movie": cast(JsonDict, {"path": "/tmp/m.mp4", "sha256": "a" * 64}),
                "created_at": "2026-03-02T00:00:00Z",
                "updated_at": "2026-03-02T00:00:00Z",
                "current_stage": "P1",
                "config": cast(
                    JsonDict, {"features": cast(JsonDict, {"content_classification": True})}
                ),
                "stages": cast(
                    JsonDict,
                    {
                        "P0": cast(JsonDict, {"status": "approved", "modules": cast(JsonDict, {})}),
                        "P1": cast(
                            JsonDict,
                            {
                                "status": "running",
                                "modules": cast(
                                    JsonDict,
                                    {
                                        "03-note-taking": cast(
                                            JsonDict,
                                            {"status": "done", "attempt": 1},
                                        )
                                    },
                                ),
                            },
                        ),
                        "P2": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                        "P3": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                        "P4": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                        "P5": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                    },
                ),
            },
        )

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-Analysis",
                    "stage": "P1",
                    "gate_type": "hard",
                    "description": "",
                    "sources": {
                        "03-result": type(
                            "S", (), {"module": "03-note-taking", "file": "result.json"}
                        )(),
                        "04-result": type(
                            "S", (), {"module": "04-content-classifier", "file": "result.json"}
                        )(),
                    },
                    "checks": [],
                },
            )()
            with pytest.raises(ValueError, match="04-content-classifier"):
                cmd_checkpoint("run_20260302_001", "G-Analysis")

    def test_checkpoint_loads_profile_overrides_from_result_outputs(self, tmp_path: Path) -> None:
        run_dir = tmp_path / "run_20260302_001"
        module_dir = run_dir / "artifacts" / "04-content-classifier"
        module_dir.mkdir(parents=True)
        (module_dir / "result.json").write_text(
            '{"schema_version":"1.0","ok":true,"module_name":"04-content-classifier","module_version":"0.1.0","run_id":"run_20260302_001","attempt":1,"inputs_hash":"sha256:x","outputs":[{"role":"content_profile","path":"content_profile.json"}],"metrics":{},"provenance":{},"error":null}',
            encoding="utf-8",
        )
        (module_dir / "content_profile.json").write_text(
            '{"schema_version":"1.0","content_type":"dialogue_sparse","classification":{},"parameters":{},"gate_overrides":{"G-Script":{"words_deviation":{"expect":[-20.0,20.0]}}}}',
            encoding="utf-8",
        )
        job_data = cast(
            JsonDict,
            {
                "schema_version": "1.0",
                "run_id": "run_20260302_001",
                "movie": cast(JsonDict, {"path": "/tmp/m.mp4", "sha256": "a" * 64}),
                "created_at": "2026-03-02T00:00:00Z",
                "updated_at": "2026-03-02T00:00:00Z",
                "current_stage": "P2",
                "config": cast(
                    JsonDict, {"features": cast(JsonDict, {"content_classification": True})}
                ),
                "stages": cast(
                    JsonDict,
                    {
                        "P0": cast(JsonDict, {"status": "approved", "modules": cast(JsonDict, {})}),
                        "P1": cast(
                            JsonDict,
                            {
                                "status": "approved",
                                "modules": cast(
                                    JsonDict,
                                    {
                                        "03-note-taking": cast(
                                            JsonDict, {"status": "done", "attempt": 1}
                                        ),
                                        "04-content-classifier": cast(
                                            JsonDict,
                                            {
                                                "status": "done",
                                                "attempt": 1,
                                                "result_path": "artifacts/04-content-classifier/result.json",
                                            },
                                        ),
                                    },
                                ),
                            },
                        ),
                        "P2": cast(
                            JsonDict,
                            {
                                "status": "done",
                                "modules": cast(
                                    JsonDict,
                                    {
                                        "05-narrative-perspective": cast(
                                            JsonDict,
                                            {"status": "done", "attempt": 1},
                                        ),
                                        "06-beat-structure": cast(
                                            JsonDict,
                                            {"status": "done", "attempt": 1},
                                        ),
                                        "08-scriptwriting": cast(
                                            JsonDict,
                                            {"status": "done", "attempt": 1},
                                        ),
                                    },
                                ),
                            },
                        ),
                        "P3": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                        "P4": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                        "P5": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                    },
                ),
            },
        )
        captured_overrides = None

        def fake_evaluate(_gate: object, _artifacts: Path, overrides: object = None) -> GateResult:
            nonlocal captured_overrides
            captured_overrides = overrides
            return GateResult(
                gate_id="G-Script",
                gate_type="hard",
                stage="P2",
                status="pass",
                degraded=False,
                checks=[],
                failed_checks=[],
                warn_checks=[],
                checked_at="2026-03-02T12:00:00Z",
            )

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.commands.write_job"),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch(
                "movie_pipeline.jobctl.commands.get_artifacts_dir",
                return_value=run_dir / "artifacts",
            ),
            patch("movie_pipeline.jobctl.commands.get_run_dir", return_value=run_dir),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
            patch("movie_pipeline.jobctl.evaluator.evaluate_gate", side_effect=fake_evaluate),
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-Script",
                    "stage": "P2",
                    "gate_type": "hard",
                    "description": "",
                    "sources": {
                        "s": type("S", (), {"module": "08-scriptwriting", "file": "result.json"})()
                    },
                    "checks": [],
                },
            )()
            exit_code = cmd_checkpoint("run_20260302_001", "G-Script")

        assert exit_code == 0
        assert captured_overrides == {"words_deviation": {"expect": [-20.0, 20.0]}}

    def test_content_classification_enabled_requires_profile_for_p2_and_later(self) -> None:
        job_data = cast(
            JsonDict,
            {
                "schema_version": "1.0",
                "run_id": "run_20260302_001",
                "movie": cast(JsonDict, {"path": "/tmp/m.mp4", "sha256": "a" * 64}),
                "created_at": "2026-03-02T00:00:00Z",
                "updated_at": "2026-03-02T00:00:00Z",
                "current_stage": "P2",
                "config": cast(
                    JsonDict, {"features": cast(JsonDict, {"content_classification": True})}
                ),
                "stages": cast(
                    JsonDict,
                    {
                        "P0": cast(JsonDict, {"status": "approved", "modules": cast(JsonDict, {})}),
                        "P1": cast(
                            JsonDict,
                            {
                                "status": "approved",
                                "modules": cast(
                                    JsonDict,
                                    {
                                        "03-note-taking": cast(
                                            JsonDict, {"status": "done", "attempt": 1}
                                        ),
                                        "04-content-classifier": cast(
                                            JsonDict,
                                            {
                                                "status": "done",
                                                "attempt": 1,
                                                "result_path": "artifacts/04-content-classifier/result.json",
                                            },
                                        ),
                                    },
                                ),
                            },
                        ),
                        "P2": cast(
                            JsonDict,
                            {
                                "status": "done",
                                "modules": cast(
                                    JsonDict,
                                    {
                                        "05-narrative-perspective": cast(
                                            JsonDict, {"status": "done", "attempt": 1}
                                        ),
                                        "06-beat-structure": cast(
                                            JsonDict, {"status": "done", "attempt": 1}
                                        ),
                                        "08-scriptwriting": cast(
                                            JsonDict, {"status": "done", "attempt": 1}
                                        ),
                                    },
                                ),
                            },
                        ),
                        "P3": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                        "P4": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                        "P5": cast(JsonDict, {"status": "pending", "modules": cast(JsonDict, {})}),
                    },
                ),
            },
        )

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.commands.get_artifacts_dir", return_value=Path("/tmp")),
            patch(
                "movie_pipeline.jobctl.commands.get_run_dir",
                return_value=Path("/tmp/run_20260302_001"),
            ),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-Script",
                    "stage": "P2",
                    "gate_type": "hard",
                    "description": "",
                    "sources": {
                        "s": type("S", (), {"module": "08-scriptwriting", "file": "result.json"})()
                    },
                    "checks": [],
                },
            )()
            with pytest.raises(ValueError, match="content_profile is required"):
                cmd_checkpoint("run_20260302_001", "G-Script")

    def test_g_produce_blocked_when_g_tts_hard_fail(self) -> None:
        prereqs = _all_p3_prereqs_passed()
        prereqs["G-TTS"] = _gate_result_dict("G-TTS", "hard_fail", "hard")
        job_data = _make_p3_job_data(
            p3_status="failed",
            existing_gates=prereqs,
        )

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.gate_loader.load_gate") as mock_load,
        ):
            mock_load.return_value = type(
                "G",
                (),
                {
                    "gate_id": "G-Produce",
                    "stage": "P3",
                    "gate_type": "soft",
                    "sources": {"s": type("S", (), {"module": "13-audio-design"})()},
                    "checks": [],
                    "description": "",
                },
            )()
            with pytest.raises(ValueError, match="hard_fail"):
                cmd_checkpoint("run_20260302_001", "G-Produce")
