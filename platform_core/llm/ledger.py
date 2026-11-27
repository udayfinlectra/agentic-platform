"""Append-only cost ledger: one JSON line per model call (blueprint §6). No prompts, no keys."""

from __future__ import annotations

import json
import threading
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from .types import Usage


class Ledger(Protocol):
    def record(self, **entry: Any) -> None: ...


class NullLedger:
    def record(self, **entry: Any) -> None:
        return None


class MemoryLedger:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    def record(self, **entry: Any) -> None:
        self.entries.append(_normalise(entry))


class JsonlLedger:
    def __init__(self, path: str | Path):
        self._path = Path(path)
        self._lock = threading.Lock()

    def record(self, **entry: Any) -> None:
        line = json.dumps(_normalise(entry), sort_keys=True)
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")


def _normalise(entry: dict[str, Any]) -> dict[str, Any]:
    out = {"ts": datetime.now(UTC).isoformat()}
    for key, value in entry.items():
        out[key] = asdict(value) if isinstance(value, Usage) else value
    return out
