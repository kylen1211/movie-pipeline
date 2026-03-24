from __future__ import annotations

import json
from datetime import UTC, datetime

from movie_pipeline.core.paths import get_events_path


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def append_event(run_id: str, event: dict[str, object]) -> None:
    event_data = dict(event)
    _ = event_data.setdefault("ts", _utc_now_iso())
    events_path = get_events_path(run_id)
    _ = events_path.parent.mkdir(parents=True, exist_ok=True)
    with events_path.open("a", encoding="utf-8") as f:
        _ = f.write(json.dumps(event_data, ensure_ascii=False))
        _ = f.write("\n")
