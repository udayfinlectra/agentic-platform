"""Load the provider OpenAPI spec and validate payloads against its schemas (contract checks)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import jsonschema
import yaml

SPEC_PATH = Path(__file__).with_name("provider") / "notifyhub.openapi.yaml"


@lru_cache
def spec() -> dict:
    return yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))


def _resolve(node):
    """Inline local $refs so jsonschema can validate a fragment on its own."""
    if isinstance(node, dict):
        if "$ref" in node:
            target = spec()
            for part in node["$ref"].lstrip("#/").split("/"):
                target = target[part]
            return _resolve(target)
        return {k: _resolve(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve(v) for v in node]
    return node


def schema(name: str) -> dict:
    return _resolve(spec()["components"]["schemas"][name])


def response_schema(path: str, method: str, status: int) -> dict:
    resp = _resolve(spec()["paths"][path][method]["responses"][str(status)])
    return resp["content"]["application/json"]["schema"]


def example(path: str, method: str, status: int) -> dict:
    resp = _resolve(spec()["paths"][path][method]["responses"][str(status)])
    return resp["content"]["application/json"]["example"]


def validate(instance, schema_: dict) -> None:
    jsonschema.validate(instance, schema_, format_checker=jsonschema.FormatChecker())
