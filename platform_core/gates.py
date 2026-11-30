"""Gate service: how the platform asks a person to decide (blueprint §16).

The Scheduler only talks to the GateService protocol. Implementations:
  - ScriptedGates: decisions from a script (tests, dry runs)
  - RecordingGates: wraps any service and writes request/decision records to the run store
  - (next) LangflowGates: native Human Input node via /api/v2/workflows pending + resume (P1 spike)
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from .runstore import RunStore

Decision = Literal["approve", "request_changes", "reject", "raise_budget", "stop", "send_back", "retry"]


@dataclass(frozen=True)
class GateRequest:
    gate: str  # e.g. G-URS, G-BE, E1
    stage: str | None
    round: int
    summary: str
    artifacts: dict[str, str] = field(default_factory=dict)  # artifact name -> sha256
    allowed: tuple[str, ...] = ("approve", "request_changes", "reject")
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GateDecision:
    decision: Decision
    reviewer: str = "unknown"
    comment: str = ""
    data: dict[str, Any] = field(default_factory=dict)


class GateService(Protocol):
    async def request(self, req: GateRequest) -> GateDecision: ...


class ScriptedGates:
    """Decisions come from a dict gate -> list of decisions (consumed per round) or a callable."""

    def __init__(self, script: dict[str, list[GateDecision]] | Callable[[GateRequest], GateDecision] | None = None,
                 default: GateDecision | None = None, delay_s: float = 0.0):
        self._script = script
        self._default = default or GateDecision("approve", reviewer="script")
        self._delay = delay_s
        self.requests: list[GateRequest] = []

    async def request(self, req: GateRequest) -> GateDecision:
        self.requests.append(req)
        if self._delay:
            await asyncio.sleep(self._delay)
        if callable(self._script):
            return self._script(req)
        queue = (self._script or {}).get(req.gate)
        return queue.pop(0) if queue else self._default


class RecordingGates:
    """Writes append-only request/decision records and refuses decisions that are not allowed."""

    def __init__(self, inner: GateService, store: RunStore):
        self._inner = inner
        self._store = store

    async def request(self, req: GateRequest) -> GateDecision:
        self._store.write_gate_request(req.gate, req.round, {
            "stage": req.stage, "summary": req.summary, "artifacts": req.artifacts,
            "allowed": list(req.allowed), "data": req.data,
        })
        decision = await self._inner.request(req)
        if decision.decision not in req.allowed:
            raise ValueError(f"{req.gate}: decision {decision.decision!r} not in {req.allowed}")
        current = {name: self._store.artifact_hash(name) for name in req.artifacts}
        if current != req.artifacts:
            raise RuntimeError(f"{req.gate}: artifacts changed after the request; the approval is void")
        self._store.write_gate_decision(req.gate, req.round, {
            "decision": decision.decision, "reviewer": decision.reviewer, "comment": decision.comment,
            "artifacts": req.artifacts, "data": decision.data,
        })
        return decision
