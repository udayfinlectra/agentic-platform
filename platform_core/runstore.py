"""Run store (blueprint §11): runs/<run-id>/ with state, artifacts, approvals and an event log.

Artifacts are hashed so a gate approval can be bound to exactly what was reviewed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _now() -> str:
    return datetime.now(UTC).isoformat()


# Windows refuses to replace or open a file while another process holds it open without delete sharing (the Approval Inbox,
# the run page and the Langflow nodes all read state.json every few seconds), with PermissionError "Access is denied".
# Such a clash lasts milliseconds, so file reads and the final replace of a write are retried for a few seconds.
RETRY_S, RETRY_STEP_S = 5.0, 0.05


def _retry(action):
    deadline = time.monotonic() + RETRY_S
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(RETRY_STEP_S)


def read_text(path: Path) -> str:
    """A file's text; a read that clashes with a replace by another process is retried."""
    return _retry(lambda: path.read_text(encoding="utf-8"))


def _check(name: str, what: str) -> str:
    if not _SAFE.match(name) or ".." in name:
        raise ValueError(f"unsafe {what} name: {name!r}")
    return name


def _canonical(data: Any) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_of(data: Any) -> str:
    return hashlib.sha256(_canonical(data)).hexdigest()


class RunStore:
    def __init__(self, root: str | Path, run_id: str):
        self.run_id = _check(run_id, "run")
        self.path = Path(root) / run_id
        self._lock = threading.Lock()

    @classmethod
    def create(cls, root: str | Path, run_id: str, **state: Any) -> RunStore:
        store = cls(root, run_id)
        if store.path.exists():
            raise FileExistsError(f"run {run_id} already exists at {store.path}")
        for sub in ("artifacts", "approvals", "llm", "checks", "logs"):
            (store.path / sub).mkdir(parents=True, exist_ok=True)
        store.save_state({"run_id": run_id, "status": "created", "created_at": _now(), **state})
        return store

    # -- state --------------------------------------------------------------------------

    def load_state(self) -> dict[str, Any]:
        return json.loads(read_text(self.path / "state.json"))

    def save_state(self, state: dict[str, Any]) -> None:
        self._atomic_write(self.path / "state.json", json.dumps(state, indent=2, sort_keys=True))

    def update_state(self, **changes: Any) -> dict[str, Any]:
        with self._lock:
            state = self.load_state()
            state.update(changes, updated_at=_now())
            self.save_state(state)
            return state

    # -- artifacts ----------------------------------------------------------------------

    def write_artifact(self, name: str, data: Any) -> str:
        path = self.path / "artifacts" / f"{_check(name, 'artifact')}.json"
        self._atomic_write(path, json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False))
        return sha256_of(data)

    def read_artifact(self, name: str) -> Any:
        return json.loads(read_text(self.path / "artifacts" / f"{_check(name, 'artifact')}.json"))

    def artifact_hash(self, name: str) -> str:
        return sha256_of(self.read_artifact(name))

    # -- approvals (append-only) --------------------------------------------------------

    def write_gate_request(self, gate: str, round_: int, payload: dict[str, Any]) -> Path:
        return self._write_once(f"{_check(gate, 'gate')}-request-r{round_}.json", {"gate": gate, "round": round_, "at": _now(), **payload})

    def write_gate_decision(self, gate: str, round_: int, payload: dict[str, Any]) -> Path:
        return self._write_once(f"{_check(gate, 'gate')}-decision-r{round_}.json", {"gate": gate, "round": round_, "at": _now(), **payload})

    def gate_rounds(self, gate: str) -> int:
        return len(list((self.path / "approvals").glob(f"{_check(gate, 'gate')}-request-r*.json")))

    # -- events -------------------------------------------------------------------------

    def append_event(self, event: dict[str, Any]) -> None:
        line = json.dumps({"at": _now(), **event}, sort_keys=True, default=str)
        with self._lock, (self.path / "events.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def events(self) -> list[dict[str, Any]]:
        path = self.path / "events.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in read_text(path).splitlines() if line]

    # -- helpers ------------------------------------------------------------------------

    def _write_once(self, filename: str, payload: dict[str, Any]) -> Path:
        path = self.path / "approvals" / filename
        if path.exists():
            raise FileExistsError(f"approval records are append-only: {path.name} exists")
        self._atomic_write(path, json.dumps(payload, indent=2, sort_keys=True, default=str))
        return path

    @staticmethod
    def _atomic_write(path: Path, text: str) -> None:
        """Write to a temporary file of this writer (process and thread), then replace the target in one step; the replace is
        retried while another process has the target open (Windows)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(text, encoding="utf-8")
        try:
            _retry(lambda: tmp.replace(path))
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
