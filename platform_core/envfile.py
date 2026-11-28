"""Load the project's `.env` into the process environment for the command-line entry points.

Values already set in the environment win (override=False), so a key set in the shell is never replaced. Only names are
ever reported; values are never printed or logged.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def parse(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if name.replace("_", "").isalnum() and value:
            out[name] = value
    return out


def load_env(path: str | Path | None = None, override: bool = False) -> list[str]:
    """Set variables from `.env` (default: the repo root). Returns the names that were set."""
    file = Path(path) if path else Path(os.environ.get("AGENTIC_ENV_FILE") or ROOT / ".env")
    if not file.is_file():
        return []
    loaded = []
    for name, value in parse(file.read_text(encoding="utf-8-sig")).items():
        if override or not os.environ.get(name):
            os.environ[name] = value
            loaded.append(name)
    return loaded
