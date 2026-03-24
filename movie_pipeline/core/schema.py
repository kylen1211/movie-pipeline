from __future__ import annotations

import json
import importlib
from functools import lru_cache
from typing import Protocol, cast

from movie_pipeline.core.paths import CONTRACTS_DIR

JsonDict = dict[str, object]


class _Validator(Protocol):
    def validate(self, instance: object) -> None: ...


class _ValidatorFactory(Protocol):
    def __call__(self, schema: object, format_checker: object | None = None) -> _Validator: ...


def _load_schema(file_name: str) -> JsonDict:
    schema_path = CONTRACTS_DIR / file_name
    with schema_path.open("r", encoding="utf-8") as f:
        data = cast(object, json.load(f))
    if not isinstance(data, dict):
        raise ValueError(f"Schema must be a JSON object: {file_name}")
    return cast(JsonDict, data)


@lru_cache(maxsize=None)
def _validator(file_name: str) -> _Validator:
    schema = _load_schema(file_name)
    module = importlib.import_module("jsonschema")
    validator_factory = cast(_ValidatorFactory, getattr(module, "Draft202012Validator"))
    checker_factory = cast(type[object], getattr(module, "FormatChecker"))
    return validator_factory(schema, format_checker=checker_factory())


def _validate(data: JsonDict, file_name: str) -> None:
    _validator(file_name).validate(data)


def validate_job(data: JsonDict) -> None:
    _validate(data, "job.schema.json")


def validate_result(data: JsonDict) -> None:
    _validate(data, "module-result.schema.json")


def validate_manifest(data: JsonDict) -> None:
    _validate(data, "input-manifest.schema.json")
