from __future__ import annotations

# Author: Jimi
from pathlib import Path
from typing import cast
from unittest.mock import patch

from movie_pipeline.jobctl.commands import JsonDict, cmd_merge_result


def _make_job_data(stage: str = "P1", stage_status: str = "running") -> JsonDict:
    return cast(
        JsonDict,
        {
            "schema_version": "1.0",
            "run_id": "run_20260302_001",
            "movie": cast(JsonDict, {"path": "/tmp/m.mp4", "sha256": "a" * 64}),
            "created_at": "2026-03-02T00:00:00Z",
            "updated_at": "2026-03-02T00:00:00Z",
            "current_stage": stage,
            "stages": cast(
                JsonDict,
                {
                    s: cast(
                        JsonDict,
                        {
                            "status": stage_status if s == stage else "done",
                            "modules": cast(JsonDict, {}),
                        },
                    )
                    for s in ["P0", "P1", "P2", "P3", "P4", "P5"]
                },
            ),
        },
    )


def _write_result(tmp_path: Path, data: dict[str, object]) -> Path:
    p = tmp_path / "result.json"
    import json

    p.write_text(json.dumps(data))
    return p


class TestMergeResultOk:
    def test_ok_true_sets_module_done(self, tmp_path: Path) -> None:
        job_data = _make_job_data("P1", "running")
        written: list[JsonDict] = []
        result_file = _write_result(
            tmp_path,
            {"module_name": "03-note-taking", "ok": True, "attempt": 1, "outputs": {}},
        )

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.write_job",
                side_effect=lambda _r, d: written.append(d),
            ),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch(
                "movie_pipeline.jobctl.commands.read_result",
                return_value={
                    "module_name": "03-note-taking",
                    "ok": True,
                    "attempt": 1,
                    "outputs": {},
                },
            ),
        ):
            cmd_merge_result("run_20260302_001", "03-note-taking", str(result_file))

        stages = cast(dict[str, JsonDict], written[0]["stages"])
        p1 = stages["P1"]
        modules = cast(dict[str, JsonDict], p1["modules"])
        assert modules["03-note-taking"]["status"] == "done"
        assert p1["status"] == "done"
        assert p1["gates"] == {}

    def test_feature_enabled_p1_waits_for_04_before_done(self, tmp_path: Path) -> None:
        job_data = _make_job_data("P1", "running")
        job_data["config"] = cast(
            JsonDict,
            {"features": cast(JsonDict, {"content_classification": True})},
        )
        written: list[JsonDict] = []
        result_file = _write_result(
            tmp_path,
            {"module_name": "03-note-taking", "ok": True, "attempt": 1, "outputs": {}},
        )

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.write_job",
                side_effect=lambda _r, d: written.append(d),
            ),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch(
                "movie_pipeline.jobctl.commands.read_result",
                return_value={
                    "module_name": "03-note-taking",
                    "ok": True,
                    "attempt": 1,
                    "outputs": {},
                },
            ),
        ):
            cmd_merge_result("run_20260302_001", "03-note-taking", str(result_file))

        stages = cast(dict[str, JsonDict], written[0]["stages"])
        assert stages["P1"]["status"] == "running"


class TestMergeResultDegradable:
    def test_degradable_sets_module_done(self, tmp_path: Path) -> None:
        job_data = _make_job_data("P1", "running")
        written: list[JsonDict] = []
        result_data = cast(
            JsonDict,
            {
                "module_name": "03-note-taking",
                "ok": False,
                "attempt": 1,
                "error": {"tier": "degradable", "message": "ASR partial"},
                "outputs": {},
            },
        )
        result_file = _write_result(tmp_path, result_data)

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.write_job",
                side_effect=lambda _r, d: written.append(d),
            ),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch("movie_pipeline.jobctl.commands.read_result", return_value=result_data),
        ):
            cmd_merge_result("run_20260302_001", "03-note-taking", str(result_file))

        stages = cast(dict[str, JsonDict], written[0]["stages"])
        p1 = stages["P1"]
        modules = cast(dict[str, JsonDict], p1["modules"])
        mod = modules["03-note-taking"]
        assert mod["status"] == "done"
        assert cast(dict[str, object], mod["error"])["tier"] == "degradable"
        assert p1["status"] == "done"

    def test_merge_result_invalidates_existing_gates_and_approval(self, tmp_path: Path) -> None:
        job_data = _make_job_data("P1", "approved")
        stages = cast(dict[str, JsonDict], job_data["stages"])
        stages["P1"]["gates"] = cast(
            JsonDict, {"G-Analysis": cast(JsonDict, {"gate_id": "G-Analysis"})}
        )
        stages["P1"]["approved_at"] = "2026-03-02T12:00:00Z"
        written: list[JsonDict] = []
        result_data = cast(
            JsonDict,
            {
                "module_name": "03-note-taking",
                "ok": False,
                "attempt": 1,
                "error": {"tier": "degradable", "message": "ASR partial"},
                "outputs": {},
            },
        )
        result_file = _write_result(tmp_path, result_data)

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.write_job",
                side_effect=lambda _r, d: written.append(d),
            ),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch("movie_pipeline.jobctl.commands.read_result", return_value=result_data),
        ):
            cmd_merge_result("run_20260302_001", "03-note-taking", str(result_file))

        p1 = cast(dict[str, JsonDict], written[0]["stages"])["P1"]
        assert p1["gates"] == {}
        assert "approved_at" not in p1


class TestMergeResultUnrecoverable:
    def test_unrecoverable_sets_module_failed(self, tmp_path: Path) -> None:
        job_data = _make_job_data("P1", "running")
        written: list[JsonDict] = []
        result_data = cast(
            JsonDict,
            {
                "module_name": "03-note-taking",
                "ok": False,
                "attempt": 1,
                "error": {"tier": "unrecoverable", "message": "fatal"},
                "outputs": {},
            },
        )
        result_file = _write_result(tmp_path, result_data)

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.write_job",
                side_effect=lambda _r, d: written.append(d),
            ),
            patch("movie_pipeline.jobctl.commands.append_event"),
            patch("movie_pipeline.jobctl.commands.read_result", return_value=result_data),
        ):
            cmd_merge_result("run_20260302_001", "03-note-taking", str(result_file))

        stages = cast(dict[str, JsonDict], written[0]["stages"])
        p1 = stages["P1"]
        modules = cast(dict[str, JsonDict], p1["modules"])
        assert modules["03-note-taking"]["status"] == "failed"
        assert p1["status"] == "failed"
