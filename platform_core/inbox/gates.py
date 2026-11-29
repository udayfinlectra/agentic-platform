"""File protocol between a waiting run and the Approval Inbox page.

runs/<run-id>/inbox/<seq>-<gate>-r<round>.json            the request (summary, allowed decisions, data, artifact names)
runs/<run-id>/inbox/<seq>-<gate>-r<round>.decision.json   the decision, written once by the page

The run's RecordingGates still writes the append-only approval records and voids a decision whose artifacts changed.
"""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..gates import GateDecision, GateRequest
from ..runstore import RunStore

_SEQ_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(path)


class InboxGates:
    def __init__(self, store: RunStore, poll_s: float = 1.0, timeout_s: float | None = None):
        self.store, self.poll_s, self.timeout_s = store, poll_s, timeout_s
        self.dir = store.path / "inbox"

    def _next_stem(self, req: GateRequest) -> str:
        with _SEQ_LOCK:
            self.dir.mkdir(parents=True, exist_ok=True)
            seq = 1 + sum(1 for p in self.dir.glob("*.json") if not p.name.endswith(".decision.json"))
            stem = f"{seq:04d}-{req.gate}-r{req.round}"
            _write(self.dir / f"{stem}.json", {
                "run_id": self.store.run_id, "gate": req.gate, "stage": req.stage, "round": req.round, "summary": req.summary,
                "allowed": list(req.allowed), "data": req.data, "artifacts": sorted(req.artifacts), "asked_at": _now(),
                "need": self.store.load_state().get("need", ""), "topic_branch": self.store.load_state().get("topic_branch", "")})
            return stem

    async def request(self, req: GateRequest) -> GateDecision:
        stem = self._next_stem(req)
        answer = self.dir / f"{stem}.decision.json"
        waited = 0.0
        while not answer.exists():
            if self.timeout_s is not None and waited >= self.timeout_s:
                raise TimeoutError(f"{req.gate}: no decision in the Approval Inbox after {self.timeout_s}s")
            await asyncio.sleep(self.poll_s)
            waited += self.poll_s
        data = json.loads(answer.read_text(encoding="utf-8"))
        return GateDecision(data["decision"], reviewer=data.get("reviewer", "inbox"), comment=data.get("comment", ""), data=data.get("data", {}))


def pending(runs_root: str | Path) -> list[dict[str, Any]]:
    """Every waiting request across the runs, oldest first."""
    out = []
    for req in sorted(Path(runs_root).glob("*/inbox/*.json")):
        if req.name.endswith((".decision.json", ".superseded.json")) or req.with_name(req.stem + ".decision.json").exists() \
                or req.with_name(req.stem + ".superseded.json").exists():  # superseded: left by a stopped run
            continue
        try:
            item = json.loads(req.read_text(encoding="utf-8"))
        except ValueError:
            continue
        out.append({**item, "id": f"{req.parent.parent.name}/{req.stem}"})
    return sorted(out, key=lambda r: r.get("asked_at", ""))


def decide(runs_root: str | Path, item_id: str, decision: str, reviewer: str, comment: str = "",
           data: dict[str, Any] | None = None) -> dict[str, Any]:
    run_id, stem = item_id.split("/", 1)
    if "/" in stem or "\\" in stem or ".." in item_id:
        raise ValueError("bad id")
    req_path = Path(runs_root) / run_id / "inbox" / f"{stem}.json"
    if not req_path.exists() or req_path.with_name(req_path.stem + ".superseded.json").exists():
        raise FileNotFoundError(item_id)
    req = json.loads(req_path.read_text(encoding="utf-8"))
    if decision not in req["allowed"]:
        raise ValueError(f"{decision!r} is not allowed at {req['gate']} (allowed: {', '.join(req['allowed'])})")
    if not reviewer.strip():
        raise ValueError("reviewer is required")
    if req["gate"] == "E6" and decision == "accept" and not comment.strip():
        raise ValueError("accepting a destructive change needs a reason")
    answer = req_path.with_name(f"{stem}.decision.json")
    if answer.exists():
        raise FileExistsError(f"{item_id} was already decided")
    record = {"decision": decision, "reviewer": reviewer.strip(), "comment": comment, "data": data or {}, "decided_at": _now()}
    _write(answer, record)
    return record
