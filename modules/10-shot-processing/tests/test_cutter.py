from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging
from unittest.mock import MagicMock, patch

from lib.cutter import probe_resolution


def test_probe_resolution_parse() -> None:
    with patch("lib.cutter.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="1280,720\n")
        w, h = probe_resolution(Path("/fake/video.mp4"))
        assert w == 1280
        assert h == 720


def test_probe_resolution_failure() -> None:
    with patch("lib.cutter.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=1, stdout="")
        w, h = probe_resolution(Path("/fake/video.mp4"))
        assert w == 0
        assert h == 0
