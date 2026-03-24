from __future__ import annotations

# Author: Jimi
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

from movie_pipeline.jobctl.commands import (
    JsonDict,
    cmd_approve,
    cmd_resume,
    cmd_validate,
)


def _make_job_data(
    stage: str = "P4",
    stage_status: str = "needs_review",
    gates: dict[str, object] | None = None,
) -> JsonDict:
    stage_data: JsonDict = {
        "status": stage_status,
        "modules": cast(JsonDict, {"17-render": cast(JsonDict, {"status": "done", "attempt": 1})}),
    }
    if gates is not None:
        stage_data["gates"] = cast(JsonDict, gates)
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


def _gate_result_dict(gate_id: str, status: str = "pass") -> JsonDict:
    return cast(
        JsonDict,
        {
            "gate_id": gate_id,
            "type": "hard",
            "quality": cast(
                JsonDict,
                {"status": status, "degraded": False, "checks": cast(JsonDict, {})},
            ),
            "checked_at": "2026-03-02T12:00:00Z",
        },
    )


class TestCmdApprove:
    def test_approve_needs_review_succeeds(self, tmp_path: Path) -> None:
        job_data = _make_job_data(
            stage_status="needs_review",
            gates={"G-Render": _gate_result_dict("G-Render")},
        )
        stages = cast(dict[str, JsonDict], job_data["stages"])
        stages["P4"] = cast(
            JsonDict,
            {
                "status": "needs_review",
                "modules": cast(
                    JsonDict, {"17-render": cast(JsonDict, {"status": "done", "attempt": 1})}
                ),
                "gates": cast(JsonDict, {"G-Render": _gate_result_dict("G-Render")}),
            },
        )

        written: list[JsonDict] = []
        events: list[dict[str, object]] = []

        def mock_write(_run_id: str, data: JsonDict) -> None:
            written.append(data)

        def mock_event(_run_id: str, event: dict[str, object]) -> None:
            events.append(event)

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.commands.write_job", side_effect=mock_write),
            patch("movie_pipeline.jobctl.commands.append_event", side_effect=mock_event),
        ):
            exit_code = cmd_approve("run_20260302_001", "P4")

        assert exit_code == 0
        assert cast(dict[str, JsonDict], written[0]["stages"])["P4"]["status"] == "approved"
        assert "approved_at" in cast(dict[str, JsonDict], written[0]["stages"])["P4"]
        assert events[0]["event"] == "stage_approved"

    def test_approve_rejects_non_needs_review(self) -> None:
        job_data = _make_job_data(stage_status="done")

        with patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data):
            with pytest.raises(ValueError, match="not in needs_review"):
                cmd_approve("run_20260302_001", "P4")

    def test_approve_rejects_missing_gate_results(self) -> None:
        job_data = _make_job_data(stage_status="needs_review")

        with patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data):
            with pytest.raises(ValueError, match="no gate results"):
                cmd_approve("run_20260302_001", "P4")

    def test_approve_rejects_incomplete_gates(self) -> None:
        job_data = _make_job_data(stage_status="needs_review")
        stages = cast(dict[str, JsonDict], job_data["stages"])
        p3_data = stages["P3"]
        p3_data["status"] = "needs_review"
        p3_data["gates"] = cast(JsonDict, {"G-TTS": _gate_result_dict("G-TTS")})

        with patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data):
            with pytest.raises(ValueError, match="missing gate results"):
                cmd_approve("run_20260302_001", "P3")


class TestCmdResume:
    def test_resume_resets_stages_from_target(self, tmp_path: Path) -> None:
        job_data = _make_job_data(stage="P5", stage_status="approved")
        stages = cast(dict[str, JsonDict], job_data["stages"])
        for s in ["P0", "P1", "P2", "P3", "P4", "P5"]:
            stages[s] = cast(
                JsonDict,
                {
                    "status": "approved",
                    "modules": cast(
                        JsonDict,
                        {"mod": cast(JsonDict, {"status": "done", "attempt": 1})},
                    ),
                    "gates": cast(JsonDict, {"G-X": _gate_result_dict("G-X")}),
                    "approved_at": "2026-03-02T12:00:00Z",
                },
            )

        written: list[JsonDict] = []
        events: list[dict[str, object]] = []

        def mock_write(_run_id: str, data: JsonDict) -> None:
            written.append(data)

        def mock_event(_run_id: str, event: dict[str, object]) -> None:
            events.append(event)

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.commands.write_job", side_effect=mock_write),
            patch("movie_pipeline.jobctl.commands.append_event", side_effect=mock_event),
        ):
            exit_code = cmd_resume("run_20260302_001", "P3")

        assert exit_code == 0
        result = written[0]
        result_stages = cast(dict[str, JsonDict], result["stages"])

        assert result_stages["P2"]["status"] == "approved"

        for s in ["P3", "P4", "P5"]:
            assert result_stages[s]["status"] == "pending"
            assert result_stages[s]["gates"] == {}
            assert "approved_at" not in result_stages[s]
            mods = cast(dict[str, JsonDict], result_stages[s]["modules"])
            for mod_data in mods.values():
                assert mod_data["status"] == "pending"
                assert mod_data["attempt"] == 2

        assert result["current_stage"] == "P3"
        assert events[0]["event"] == "stage_resume"

    def test_resume_deletes_old_gate_singular_field(self) -> None:
        job_data = _make_job_data(stage="P5", stage_status="done")
        stages = cast(dict[str, JsonDict], job_data["stages"])
        stages["P4"] = cast(
            JsonDict,
            {
                "status": "done",
                "modules": cast(
                    JsonDict,
                    {"mod": cast(JsonDict, {"status": "done", "attempt": 1})},
                ),
                "gate": _gate_result_dict("G-Render"),
            },
        )

        written: list[JsonDict] = []

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.write_job",
                side_effect=lambda _r, d: written.append(d),
            ),
            patch("movie_pipeline.jobctl.commands.append_event"),
        ):
            cmd_resume("run_20260302_001", "P4")

        result_stages = cast(dict[str, JsonDict], written[0]["stages"])
        assert "gate" not in result_stages["P4"]
        assert result_stages["P4"]["gates"] == {}


class TestCmdValidateArtifactConsistency:
    def test_validate_rejects_stale_done_module_result(self) -> None:
        job_data = _make_job_data(stage="P4", stage_status="done")
        stages = cast(dict[str, JsonDict], job_data["stages"])
        stages["P4"] = cast(
            JsonDict,
            {
                "status": "done",
                "modules": cast(
                    JsonDict,
                    {
                        "17-render": cast(
                            JsonDict,
                            {
                                "status": "done",
                                "attempt": 1,
                                "result_path": "/tmp/17-result.json",
                            },
                        )
                    },
                ),
            },
        )

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch(
                "movie_pipeline.jobctl.commands.read_result",
                return_value=cast(
                    JsonDict,
                    {
                        "module_name": "17-render",
                        "ok": False,
                        "error": {"tier": "unrecoverable", "message": "qc failed"},
                    },
                ),
            ),
        ):
            with pytest.raises(ValueError, match="17-render result .* no longer successful"):
                cmd_validate("run_20260302_001")
