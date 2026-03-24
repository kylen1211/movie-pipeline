from __future__ import annotations

# Author: Jimi
import json
from pathlib import Path

from movie_pipeline.jobctl.evaluator import evaluate_gate
from movie_pipeline.jobctl.gate_loader import Check, GateConfig, SourceRef


def _make_gate(
    gate_id: str = "G-Test",
    stage: str = "P4",
    gate_type: str = "hard",
    sources: dict[str, SourceRef] | None = None,
    checks: list[Check] | None = None,
) -> GateConfig:
    if sources is None:
        sources = {"src": SourceRef(module="17-render", file="result.json")}
    if checks is None:
        checks = [
            Check(
                id="c1",
                source="src",
                path="ok",
                op="eq",
                expect=True,
                severity="error",
                description="",
            )
        ]
    return GateConfig(
        gate_id=gate_id,
        stage=stage,
        gate_type=gate_type,
        description="",
        sources=sources,
        checks=checks,
    )


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


class TestOperatorEq:
    def test_eq_pass(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"ok": True})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="ok",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                ),
            ]
        )
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "pass"

    def test_eq_fail(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"ok": False})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="ok",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                ),
            ]
        )
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "hard_fail"


class TestOperatorNeq:
    def test_neq_pass(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"val": "abc"})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="val",
                    op="neq",
                    expect="xyz",
                    severity="error",
                    description="",
                ),
            ]
        )
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "pass"


class TestNumericOperators:
    def test_gt_pass(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"val": 5})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="val",
                    op="gt",
                    expect=3,
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "pass"

    def test_gte_boundary(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"val": 3})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="val",
                    op="gte",
                    expect=3,
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "pass"

    def test_lt_pass(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"val": 1})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="val",
                    op="lt",
                    expect=5,
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "pass"

    def test_lte_boundary(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"val": -1.0})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="val",
                    op="lte",
                    expect=-1.0,
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "pass"

    def test_between_pass(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"val": -14.0})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="val",
                    op="between",
                    expect=[-16.0, -12.0],
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "pass"

    def test_between_fail(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"val": -20.0})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="val",
                    op="between",
                    expect=[-16.0, -12.0],
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "hard_fail"

    def test_type_mismatch_fails(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"val": "not_a_number"})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="val",
                    op="gt",
                    expect=3,
                    severity="error",
                    description="",
                ),
            ]
        )
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "hard_fail"
        assert "type mismatch" in result.checks[0].message


class TestOperatorExists:
    def test_exists_in_json_pass(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"metrics": {"url": "http://x"}})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="metrics.url",
                    op="exists",
                    expect=None,
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "pass"

    def test_exists_in_json_fail(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"metrics": {}})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="metrics.url",
                    op="exists",
                    expect=None,
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "hard_fail"


class TestOperatorContains:
    def test_contains_string_pass(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"msg": "hello world"})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="msg",
                    op="contains",
                    expect="world",
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "pass"

    def test_contains_list_pass(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"tags": ["a", "b", "c"]})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="tags",
                    op="contains",
                    expect="b",
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "pass"

    def test_not_contains_pass(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"msg": "hello"})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="msg",
                    op="not_contains",
                    expect="xyz",
                    severity="error",
                    description="",
                ),
            ]
        )
        assert evaluate_gate(gate, tmp_path).status == "pass"


class TestFilesystemSource:
    def test_filesystem_exists_pass(self, tmp_path: Path) -> None:
        (tmp_path / "00-media-ingest").mkdir()
        (tmp_path / "00-media-ingest" / "proxy.mp4").write_bytes(b"fake")
        _write_json(tmp_path / "00-media-ingest" / "result.json", {"ok": True})
        gate = _make_gate(
            gate_id="G-Test",
            stage="P4",
            gate_type="hard",
            sources={"src": SourceRef(module="00-media-ingest", file="result.json")},
            checks=[
                Check(
                    id="fs1",
                    source="$filesystem",
                    path="00-media-ingest/proxy.mp4",
                    op="exists",
                    expect=None,
                    severity="error",
                    description="",
                ),
            ],
        )
        assert evaluate_gate(gate, tmp_path).status == "pass"


class TestEditRhythmWarnChecks:
    def test_q11_warn_checks_do_not_hard_fail_gate(self, tmp_path: Path) -> None:
        _write_json(
            tmp_path / "11-editing-rhythm" / "result.json",
            {
                "ok": True,
                "metrics": {
                    "overlaps": 0,
                    "duration_deviation_pct": 1.0,
                    "segments_coverage_pct": 100.0,
                    "max_continuous_gap_sec": 30.0,
                    "max_source_gap_sec": 30.0,
                    "source_overlaps": 0,
                    "trailing_source_gap_sec": 12.0,
                    "needs_review": False,
                    "transition_bridge_gap_sec": 80.0,
                    "source_jump_p95_sec": 55.0,
                    "pacing_run_length_max": 9,
                    "ending_sequence_closure_score": 0.2,
                },
            },
        )
        gate = GateConfig(
            gate_id="G-EditRhythm",
            stage="P3",
            gate_type="hard",
            description="",
            sources={"edit": SourceRef(module="11-editing-rhythm", file="result.json")},
            checks=[
                Check(
                    id="module_ok",
                    source="edit",
                    path="ok",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                ),
                Check(
                    id="transition_bridge_gap",
                    source="edit",
                    path="metrics.transition_bridge_gap_sec",
                    op="lte",
                    expect=45.0,
                    severity="warn",
                    description="",
                ),
                Check(
                    id="source_jump_p95",
                    source="edit",
                    path="metrics.source_jump_p95_sec",
                    op="lte",
                    expect=30.0,
                    severity="warn",
                    description="",
                ),
                Check(
                    id="pacing_run_length",
                    source="edit",
                    path="metrics.pacing_run_length_max",
                    op="lte",
                    expect=6,
                    severity="warn",
                    description="",
                ),
                Check(
                    id="ending_closure",
                    source="edit",
                    path="metrics.ending_sequence_closure_score",
                    op="gte",
                    expect=0.6,
                    severity="warn",
                    description="",
                ),
            ],
        )

        result = evaluate_gate(gate, tmp_path)

        assert result.status == "pass"
        failed_warns = [check for check in result.checks if check.check_id in result.warn_checks]
        assert len(failed_warns) == 4

    def test_q11_warn_checks_pass_when_metrics_within_threshold(self, tmp_path: Path) -> None:
        _write_json(
            tmp_path / "11-editing-rhythm" / "result.json",
            {
                "ok": True,
                "metrics": {
                    "transition_bridge_gap_sec": 20.0,
                    "source_jump_p95_sec": 18.0,
                    "pacing_run_length_max": 4,
                    "ending_sequence_closure_score": 0.9,
                },
            },
        )
        gate = GateConfig(
            gate_id="G-EditRhythm",
            stage="P3",
            gate_type="hard",
            description="",
            sources={"edit": SourceRef(module="11-editing-rhythm", file="result.json")},
            checks=[
                Check(
                    id="transition_bridge_gap",
                    source="edit",
                    path="metrics.transition_bridge_gap_sec",
                    op="lte",
                    expect=45.0,
                    severity="warn",
                    description="",
                ),
                Check(
                    id="source_jump_p95",
                    source="edit",
                    path="metrics.source_jump_p95_sec",
                    op="lte",
                    expect=30.0,
                    severity="warn",
                    description="",
                ),
                Check(
                    id="pacing_run_length",
                    source="edit",
                    path="metrics.pacing_run_length_max",
                    op="lte",
                    expect=6,
                    severity="warn",
                    description="",
                ),
                Check(
                    id="ending_closure",
                    source="edit",
                    path="metrics.ending_sequence_closure_score",
                    op="gte",
                    expect=0.6,
                    severity="warn",
                    description="",
                ),
            ],
        )

        result = evaluate_gate(gate, tmp_path)

        assert result.status == "pass"
        assert result.warn_checks == []


class TestShotPlanWarnChecks:
    def test_q14_shotplan_warn_checks_do_not_hard_fail_gate(self, tmp_path: Path) -> None:
        _write_json(
            tmp_path / "09-shot-planning" / "result.json",
            {
                "ok": True,
                "metrics": {
                    "coverage_pct": 100.0,
                    "max_source_gap_sec": 30.0,
                    "source_end_gap_sec": 0.0,
                    "key_beat_candidate_coverage_pct": 50.0,
                    "bridge_candidate_density": 0.2,
                    "literal_candidate_coverage_pct": 50.0,
                },
            },
        )
        gate = GateConfig(
            gate_id="G-ShotPlan",
            stage="P3",
            gate_type="hard",
            description="",
            sources={"shot": SourceRef(module="09-shot-planning", file="result.json")},
            checks=[
                Check(
                    id="module_ok",
                    source="shot",
                    path="ok",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                ),
                Check(
                    id="key_beat_candidate_coverage",
                    source="shot",
                    path="metrics.key_beat_candidate_coverage_pct",
                    op="gte",
                    expect=75.0,
                    severity="warn",
                    description="",
                ),
                Check(
                    id="bridge_candidate_density",
                    source="shot",
                    path="metrics.bridge_candidate_density",
                    op="gte",
                    expect=0.5,
                    severity="warn",
                    description="",
                ),
                Check(
                    id="literal_candidate_coverage",
                    source="shot",
                    path="metrics.literal_candidate_coverage_pct",
                    op="gte",
                    expect=75.0,
                    severity="warn",
                    description="",
                ),
            ],
        )

        result = evaluate_gate(gate, tmp_path)

        assert result.status == "pass"
        assert len(result.warn_checks) == 3


class TestRenderWarnChecks:
    def test_q14_render_semantic_warn_does_not_hard_fail_gate(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"ok": True})
        _write_json(
            tmp_path / "17-render" / "qc-report.json",
            {
                "checks": {
                    "playable": {"passed": True, "detail": "ok"},
                    "duration": {
                        "passed": True,
                        "expected_sec": 10.0,
                        "actual_sec": 10.0,
                        "drift_sec": 0.0,
                        "threshold_pct": 30,
                    },
                    "loudness": {
                        "passed": True,
                        "integrated_lufs": -14.0,
                        "true_peak_dbtp": -2.0,
                        "loudness_range_lu": 8.0,
                        "target_lufs": -14.0,
                        "acceptable_range": [-16.0, -12.0],
                        "measured_by": "loudnorm",
                    },
                    "stream_sync": {
                        "passed": True,
                        "video_duration_sec": 10.0,
                        "audio_duration_sec": 10.0,
                        "drift_sec": 0.0,
                        "max_drift_sec": 0.5,
                        "detail": "ok",
                    },
                    "ending_coverage": {
                        "passed": True,
                        "trailing_source_gap_sec": 5.0,
                        "max_source_gap_sec": 10.0,
                        "source_end_sec": 100.0,
                        "effective_total_duration_sec": 105.0,
                        "max_allowed_gap_sec": 90.0,
                        "detail": "ok",
                    },
                    "clip_diversity": {
                        "passed": True,
                        "warn": False,
                        "source_span_pct": 40.0,
                        "unique_windows": 10,
                        "max_window_pct": 20.0,
                        "detail": "ok",
                    },
                    "semantic_evidence": {
                        "passed": True,
                        "warn": True,
                        "evidence_count": 2,
                        "detail": "leading_source_gap_sec=25.000s",
                    },
                }
            },
        )
        gate = GateConfig(
            gate_id="G-Render",
            stage="P4",
            gate_type="hard",
            description="",
            sources={
                "render_result": SourceRef(module="17-render", file="result.json"),
                "render_qc": SourceRef(module="17-render", file="qc-report.json"),
            },
            checks=[
                Check(
                    id="file_playable",
                    source="render_qc",
                    path="checks.playable.passed",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                ),
                Check(
                    id="semantic_evidence",
                    source="render_qc",
                    path="checks.semantic_evidence.warn",
                    op="eq",
                    expect=False,
                    severity="warn",
                    description="",
                ),
            ],
        )

        result = evaluate_gate(gate, tmp_path)

        assert result.status == "pass"
        assert result.warn_checks == ["semantic_evidence"]

    def test_filesystem_exists_fail(self, tmp_path: Path) -> None:
        gate = _make_gate(
            gate_id="G-Test",
            stage="P4",
            gate_type="hard",
            sources={"src": SourceRef(module="00-media-ingest", file="result.json")},
            checks=[
                Check(
                    id="fs1",
                    source="$filesystem",
                    path="00-media-ingest/missing.mp4",
                    op="exists",
                    expect=None,
                    severity="error",
                    description="",
                ),
            ],
        )
        assert evaluate_gate(gate, tmp_path).status == "hard_fail"


class TestMissingPath:
    def test_missing_json_path_fails(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"other": 1})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="nonexistent.field",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                ),
            ]
        )
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "hard_fail"
        assert "path not found" in result.checks[0].message

    def test_missing_source_file_fails(self, tmp_path: Path) -> None:
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="ok",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                ),
            ]
        )
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "hard_fail"
        assert "source file not found" in result.checks[0].message


class TestSoftGateAndDegraded:
    def test_soft_gate_failure_returns_soft_fail_with_degraded(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"ok": False})
        gate = _make_gate(
            gate_type="soft",
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="ok",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                ),
            ],
        )
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "soft_fail"
        assert result.degraded is True

    def test_hard_gate_failure_returns_hard_fail_no_degraded(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"ok": False})
        gate = _make_gate(
            gate_type="hard",
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="ok",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                ),
            ],
        )
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "hard_fail"
        assert result.degraded is False


class TestWarnSeverity:
    def test_warn_only_failure_still_passes(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"ok": True, "val": 999})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="ok",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                ),
                Check(
                    id="c2",
                    source="src",
                    path="val",
                    op="lt",
                    expect=10,
                    severity="warn",
                    description="",
                ),
            ]
        )
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "pass"
        assert result.warn_checks == ["c2"]
        assert result.failed_checks == []

    def test_invalid_override_severity_raises(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"ok": True, "val": 999})
        gate = _make_gate(
            checks=[
                Check(
                    id="c1",
                    source="src",
                    path="ok",
                    op="eq",
                    expect=True,
                    severity="error",
                    description="",
                )
            ]
        )
        try:
            evaluate_gate(gate, tmp_path, overrides={"c1": {"severity": "info"}})
        except ValueError as exc:
            assert "Invalid severity" in str(exc)
        else:
            raise AssertionError("expected invalid severity override to raise ValueError")


class TestExitCodeLogic:
    def test_hard_fail_exit_code_1(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"ok": False})
        gate = _make_gate(gate_type="hard")
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "hard_fail"

    def test_soft_fail_exit_code_0(self, tmp_path: Path) -> None:
        _write_json(tmp_path / "17-render" / "result.json", {"ok": False})
        gate = _make_gate(gate_type="soft")
        result = evaluate_gate(gate, tmp_path)
        assert result.status == "soft_fail"
