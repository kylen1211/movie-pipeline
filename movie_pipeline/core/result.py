from __future__ import annotations

import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast

from movie_pipeline.core.schema import validate_result

JsonDict = dict[str, object]


def write_result(output_dir: Path, result: JsonDict) -> Path:
    validate_result(result)
    _ = output_dir.mkdir(parents=True, exist_ok=True)
    result_path = output_dir / "result.json"
    with NamedTemporaryFile("w", encoding="utf-8", dir=output_dir, delete=False) as tmp:
        json.dump(result, tmp, ensure_ascii=False, indent=2)
        _ = tmp.write("\n")
        tmp_path = Path(tmp.name)
    _ = tmp_path.replace(result_path)
    return result_path


def read_result(result_path: Path) -> JsonDict:
    with result_path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise ValueError(f"result.json is not an object: {result_path}")
    result_data = cast(JsonDict, data)
    validate_result(result_data)
    return result_data
