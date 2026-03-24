from __future__ import annotations

# Author: Jimi
import pytest

from movie_pipeline.jobctl.gate_loader import GateConfig, GateConfigError, load_gate


class TestLoadAllGates:
    @pytest.mark.parametrize(
        "gate_id",
        ["G-Ingest", "G-Analysis", "G-Script", "G-TTS", "G-Produce", "G-Render", "G-Publish"],
    )
    def test_load_all_7_gates_without_error(self, gate_id: str) -> None:
        gate = load_gate(gate_id)

        assert isinstance(gate, GateConfig)
        assert gate.gate_id == gate_id
        assert len(gate.checks) > 0
        assert len(gate.sources) > 0 or any(c.source == "$filesystem" for c in gate.checks)


class TestGateLoaderValidation:
    def test_missing_yaml_raises_file_not_found(self) -> None:
        with pytest.raises(FileNotFoundError):
            load_gate("G-NonExistent")

    def test_gate_id_mismatch_raises_config_error(self, tmp_path: object) -> None:
        from pathlib import Path
        from unittest.mock import patch

        import yaml

        yaml_content = {
            "gate_id": "G-Wrong",
            "stage": "P0",
            "type": "hard",
            "sources": {"src": {"module": "00-media-ingest", "file": "result.json"}},
            "checks": [{"id": "c1", "source": "src", "path": "ok", "op": "eq", "expect": True}],
        }
        fake_dir = Path(str(tmp_path))
        fake_yaml = fake_dir / "G-Ingest.yaml"
        fake_yaml.write_text(yaml.dump(yaml_content))

        with patch("movie_pipeline.jobctl.gate_loader.GATES_DIR", fake_dir):
            with pytest.raises(GateConfigError, match="gate_id mismatch"):
                load_gate("G-Ingest")

    def test_invalid_stage_raises_config_error(self, tmp_path: object) -> None:
        from pathlib import Path
        from unittest.mock import patch

        import yaml

        yaml_content = {
            "gate_id": "G-Ingest",
            "stage": "P9",
            "type": "hard",
            "sources": {"src": {"module": "00-media-ingest", "file": "result.json"}},
            "checks": [{"id": "c1", "source": "src", "path": "ok", "op": "eq", "expect": True}],
        }
        fake_dir = Path(str(tmp_path))
        fake_yaml = fake_dir / "G-Ingest.yaml"
        fake_yaml.write_text(yaml.dump(yaml_content))

        with patch("movie_pipeline.jobctl.gate_loader.GATES_DIR", fake_dir):
            with pytest.raises(GateConfigError, match="Invalid stage"):
                load_gate("G-Ingest")

    def test_stage_gate_mismatch_raises_config_error(self, tmp_path: object) -> None:
        from pathlib import Path
        from unittest.mock import patch

        import yaml

        yaml_content = {
            "gate_id": "G-Ingest",
            "stage": "P1",
            "type": "hard",
            "sources": {"src": {"module": "00-media-ingest", "file": "result.json"}},
            "checks": [{"id": "c1", "source": "src", "path": "ok", "op": "eq", "expect": True}],
        }
        fake_dir = Path(str(tmp_path))
        fake_yaml = fake_dir / "G-Ingest.yaml"
        fake_yaml.write_text(yaml.dump(yaml_content))

        with patch("movie_pipeline.jobctl.gate_loader.GATES_DIR", fake_dir):
            with pytest.raises(GateConfigError, match="should map to stage"):
                load_gate("G-Ingest")

    def test_invalid_op_raises_config_error(self, tmp_path: object) -> None:
        from pathlib import Path
        from unittest.mock import patch

        import yaml

        yaml_content = {
            "gate_id": "G-Ingest",
            "stage": "P0",
            "type": "hard",
            "sources": {"src": {"module": "00-media-ingest", "file": "result.json"}},
            "checks": [{"id": "c1", "source": "src", "path": "ok", "op": "banana", "expect": True}],
        }
        fake_dir = Path(str(tmp_path))
        fake_yaml = fake_dir / "G-Ingest.yaml"
        fake_yaml.write_text(yaml.dump(yaml_content))

        with patch("movie_pipeline.jobctl.gate_loader.GATES_DIR", fake_dir):
            with pytest.raises(GateConfigError, match="invalid op"):
                load_gate("G-Ingest")

    def test_duplicate_check_id_raises_config_error(self, tmp_path: object) -> None:
        from pathlib import Path
        from unittest.mock import patch

        import yaml

        yaml_content = {
            "gate_id": "G-Ingest",
            "stage": "P0",
            "type": "hard",
            "sources": {"src": {"module": "00-media-ingest", "file": "result.json"}},
            "checks": [
                {"id": "dup", "source": "src", "path": "ok", "op": "eq", "expect": True},
                {"id": "dup", "source": "src", "path": "ok", "op": "eq", "expect": False},
            ],
        }
        fake_dir = Path(str(tmp_path))
        fake_yaml = fake_dir / "G-Ingest.yaml"
        fake_yaml.write_text(yaml.dump(yaml_content))

        with patch("movie_pipeline.jobctl.gate_loader.GATES_DIR", fake_dir):
            with pytest.raises(GateConfigError, match="Duplicate check id"):
                load_gate("G-Ingest")

    def test_filesystem_source_with_non_exists_op_raises(self, tmp_path: object) -> None:
        from pathlib import Path
        from unittest.mock import patch

        import yaml

        yaml_content = {
            "gate_id": "G-Ingest",
            "stage": "P0",
            "type": "hard",
            "sources": {"src": {"module": "00-media-ingest", "file": "result.json"}},
            "checks": [
                {
                    "id": "c1",
                    "source": "$filesystem",
                    "path": "some/file.txt",
                    "op": "eq",
                    "expect": True,
                }
            ],
        }
        fake_dir = Path(str(tmp_path))
        fake_yaml = fake_dir / "G-Ingest.yaml"
        fake_yaml.write_text(yaml.dump(yaml_content))

        with patch("movie_pipeline.jobctl.gate_loader.GATES_DIR", fake_dir):
            with pytest.raises(GateConfigError, match="only supports 'exists'"):
                load_gate("G-Ingest")

    def test_between_with_non_list_expect_raises(self, tmp_path: object) -> None:
        from pathlib import Path
        from unittest.mock import patch

        import yaml

        yaml_content = {
            "gate_id": "G-Ingest",
            "stage": "P0",
            "type": "hard",
            "sources": {"src": {"module": "00-media-ingest", "file": "result.json"}},
            "checks": [{"id": "c1", "source": "src", "path": "val", "op": "between", "expect": 5}],
        }
        fake_dir = Path(str(tmp_path))
        fake_yaml = fake_dir / "G-Ingest.yaml"
        fake_yaml.write_text(yaml.dump(yaml_content))

        with patch("movie_pipeline.jobctl.gate_loader.GATES_DIR", fake_dir):
            with pytest.raises(GateConfigError, match="between"):
                load_gate("G-Ingest")
