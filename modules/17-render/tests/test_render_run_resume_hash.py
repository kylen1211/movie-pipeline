from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Callable, cast

MODULE_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = MODULE_ROOT.parent.parent


def _load_run_module() -> object:
    for name in list(sys.modules):
        if name == "lib" or name.startswith("lib."):
            del sys.modules[name]

    sys.path.insert(0, str(PROJECT_ROOT))
    sys.path.insert(0, str(MODULE_ROOT))
    try:
        spec = importlib.util.spec_from_file_location("render_run", MODULE_ROOT / "run.py")
        if spec is None or spec.loader is None:
            raise ImportError("Cannot load render run module")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        _ = sys.path.pop(0)
        _ = sys.path.pop(0)


_run = _load_run_module()
compute_inputs_hash = cast(
    Callable[[dict[str, object]], str], getattr(_run, "_manifest_inputs_hash")
)
RenderFailure = cast(type[Exception], getattr(_run, "RenderFailure"))
ensure_edl_ready_for_render = cast(
    Callable[[dict[str, object]], None], getattr(_run, "_ensure_edl_ready_for_render")
)


class TestResumeHash(unittest.TestCase):
    def test_inputs_hash_changes_when_input_file_changes_without_manifest_sha(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir) / "edl-timeline.json"
            _ = temp_path.write_text('{"duration": 1}\n', encoding="utf-8")

            manifest: dict[str, object] = {
                "module_name": "17-render",
                "module_version": "0.1.0",
                "run_id": "run_test_resume_hash",
                "params": {"output_resolution": "720p"},
                "inputs": [
                    {
                        "role": "edl_timeline",
                        "path": str(temp_path),
                    }
                ],
            }

            hash_before = compute_inputs_hash(manifest)
            _ = temp_path.write_text('{"duration": 2}\n', encoding="utf-8")
            hash_after = compute_inputs_hash(manifest)

            self.assertNotEqual(hash_before, hash_after)


class TestEdlRenderGuard(unittest.TestCase):
    def test_rejects_edl_with_source_overlaps(self) -> None:
        with self.assertRaises(RenderFailure):
            ensure_edl_ready_for_render(
                {
                    "validation": {"source_overlaps": 2},
                    "needs_review": False,
                }
            )

    def test_rejects_edl_marked_needs_review(self) -> None:
        with self.assertRaises(RenderFailure):
            ensure_edl_ready_for_render(
                {
                    "validation": {"source_overlaps": 0},
                    "needs_review": True,
                }
            )


if __name__ == "__main__":
    _ = unittest.main()
