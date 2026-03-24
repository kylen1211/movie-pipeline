from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.style import DEFAULT_STYLE, load_style_config, style_fingerprint


def test_default_style() -> None:
    config = load_style_config(None)
    assert config == DEFAULT_STYLE
    assert config["brightness"] == 0.0
    assert config["contrast"] == 1.0


def test_load_custom_style() -> None:
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump({"brightness": 0.1, "contrast": 1.2}, f)
        f.flush()
        config = load_style_config(Path(f.name))
    assert config["brightness"] == 0.1
    assert config["contrast"] == 1.2
    assert config["saturation"] == 1.0


def test_fingerprint_deterministic() -> None:
    fp1 = style_fingerprint(DEFAULT_STYLE)
    fp2 = style_fingerprint(DEFAULT_STYLE)
    assert fp1 == fp2
    assert len(fp1) == 16


def test_fingerprint_changes() -> None:
    fp1 = style_fingerprint(DEFAULT_STYLE)
    modified = dict(DEFAULT_STYLE)
    modified["brightness"] = 0.5
    fp2 = style_fingerprint(modified)
    assert fp1 != fp2
