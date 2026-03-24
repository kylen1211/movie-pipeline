from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast

from movie_pipeline.core.paths import PROJECT_ROOT, get_job_path
from movie_pipeline.core.schema import validate_job


JsonDict = dict[str, object]


def read_job(run_id: str) -> JsonDict:
    job_path = get_job_path(run_id)
    with job_path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise ValueError(f"job.json is not an object: {job_path}")
    return cast(JsonDict, data)


def write_job(run_id: str, data: JsonDict) -> None:
    validate_job(data)
    job_path = get_job_path(run_id)
    _ = job_path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=job_path.parent, delete=False) as tmp:
        json.dump(data, tmp, ensure_ascii=False, indent=2)
        _ = tmp.write("\n")
        tmp_path = Path(tmp.name)
    _ = tmp_path.replace(job_path)


def generate_run_id() -> str:
    day = datetime.now(UTC).strftime("%Y%m%d")
    runs_dir = PROJECT_ROOT / "runs"
    _ = runs_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"run_{day}_"
    max_seq = 0
    for path in runs_dir.iterdir():
        name = path.name
        if not path.is_dir() or not name.startswith(prefix):
            continue
        parts = name.split("_")
        if len(parts) != 3 or not parts[2].isdigit():
            continue
        max_seq = max(max_seq, int(parts[2]))
    return f"{prefix}{max_seq + 1:03d}"
