from __future__ import annotations

from pathlib import Path


def _detect_project_root() -> Path:
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "pyproject.toml").exists():
            return parent
    msg = "Cannot detect project root: pyproject.toml not found"
    raise RuntimeError(msg)


PROJECT_ROOT = _detect_project_root()
CONTRACTS_DIR = PROJECT_ROOT / "contracts"


def get_run_dir(run_id: str) -> Path:
    return PROJECT_ROOT / "runs" / run_id


def get_job_path(run_id: str) -> Path:
    return get_run_dir(run_id) / "job.json"


def get_events_path(run_id: str) -> Path:
    return get_run_dir(run_id) / "events.ndjson"


def get_artifacts_dir(run_id: str) -> Path:
    return get_run_dir(run_id) / "artifacts"
