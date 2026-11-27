"""Contract checks (V1): every artifact handed between stages must match its JSON Schema."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema

CONTRACTS_DIR = Path(__file__).resolve().parents[1] / "contracts"


@dataclass(frozen=True)
class ContractResult:
    contract: str
    ok: bool
    errors: tuple[str, ...] = ()


@lru_cache
def load_contract(name: str, directory: str | None = None) -> dict[str, Any]:
    path = Path(directory or CONTRACTS_DIR) / f"{name}.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return schema


def check_contract(name: str, artifact: Any, directory: str | None = None) -> ContractResult:
    schema = load_contract(name, directory)
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    errors = sorted(
        f"{'/'.join(str(p) for p in err.absolute_path) or '<root>'}: {err.message}" for err in validator.iter_errors(artifact)
    )
    return ContractResult(contract=name, ok=not errors, errors=tuple(errors))
