from __future__ import annotations

# Author: Jimi
from typing import cast
from unittest.mock import patch

from movie_pipeline.jobctl.commands import (
    JsonDict,
    cmd_approve,
    get_stage_gate_results,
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


class TestGetStageGateResults:
    def test_new_gates_map_returned(self) -> None:
        stage_data: JsonDict = {
            "status": "needs_review",
            "modules": cast(JsonDict, {}),
            "gates": cast(JsonDict, {"G-Render": _gate_result_dict("G-Render")}),
        }
        result = get_stage_gate_results(stage_data)
        assert "G-Render" in result

    def test_old_gate_singular_fallback(self) -> None:
        stage_data: JsonDict = {
            "status": "needs_review",
            "modules": cast(JsonDict, {}),
            "gate": _gate_result_dict("G-Render"),
        }
        result = get_stage_gate_results(stage_data)
        assert "G-Render" in result

    def test_empty_data_returns_empty_dict(self) -> None:
        stage_data: JsonDict = {
            "status": "pending",
            "modules": cast(JsonDict, {}),
        }
        result = get_stage_gate_results(stage_data)
        assert result == {}

    def test_gates_key_exists_as_empty_dict_returns_empty_not_fallback(self) -> None:
        """验收标准 #18: {gates:{}, gate:{...}} 返回 {} — gates 键存在即优先"""
        stage_data: JsonDict = {
            "status": "needs_review",
            "modules": cast(JsonDict, {}),
            "gates": cast(JsonDict, {}),
            "gate": _gate_result_dict("G-Render"),
        }
        result = get_stage_gate_results(stage_data)
        assert result == {}

    def test_gates_with_data_ignores_old_gate(self) -> None:
        stage_data: JsonDict = {
            "status": "needs_review",
            "modules": cast(JsonDict, {}),
            "gates": cast(JsonDict, {"G-New": _gate_result_dict("G-New")}),
            "gate": _gate_result_dict("G-Old"),
        }
        result = get_stage_gate_results(stage_data)
        assert "G-New" in result
        assert "G-Old" not in result


class TestCallChainWiring:
    """验收标准 #19: cmd_checkpoint / cmd_approve 通过 get_stage_gate_results 读取"""

    def test_cmd_approve_uses_get_stage_gate_results(self) -> None:
        job_data = cast(
            JsonDict,
            {
                "schema_version": "1.0",
                "run_id": "run_20260302_001",
                "movie": cast(JsonDict, {"path": "/tmp/m.mp4", "sha256": "a" * 64}),
                "created_at": "2026-03-02T00:00:00Z",
                "updated_at": "2026-03-02T00:00:00Z",
                "current_stage": "P4",
                "stages": cast(
                    JsonDict,
                    {
                        s: cast(JsonDict, {"status": "done", "modules": cast(JsonDict, {})})
                        for s in ["P0", "P1", "P2", "P3", "P4", "P5"]
                    },
                ),
            },
        )
        stages = cast(dict[str, JsonDict], job_data["stages"])
        stages["P4"] = cast(
            JsonDict,
            {
                "status": "needs_review",
                "modules": cast(JsonDict, {}),
                "gate": _gate_result_dict("G-Render"),
            },
        )

        with (
            patch("movie_pipeline.jobctl.commands.read_job", return_value=job_data),
            patch("movie_pipeline.jobctl.commands.write_job"),
            patch("movie_pipeline.jobctl.commands.append_event"),
        ):
            exit_code = cmd_approve("run_20260302_001", "P4")

        assert exit_code == 0
