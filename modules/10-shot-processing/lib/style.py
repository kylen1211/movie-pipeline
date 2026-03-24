from __future__ import annotations

import json
from pathlib import Path

JsonDict = dict[str, object]

DEFAULT_STYLE: JsonDict = {
    "brightness": 0.0,
    "contrast": 1.0,
    "saturation": 1.0,
    "watermark_anchor": "bottom_right",
    "watermark_opacity": 0.0,
    "crop_safe_margin_pct": 0.0,
}


def load_style_config(path: Path | None) -> JsonDict:
    if path is not None and path.is_file():
        with open(path) as f:
            data = json.load(f)
        merged = dict(DEFAULT_STYLE)
        merged.update(data)
        return merged
    return dict(DEFAULT_STYLE)


def style_fingerprint(config: JsonDict) -> str:
    import hashlib

    raw = json.dumps(config, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]
