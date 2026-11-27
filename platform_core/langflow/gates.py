"""GateService on Langflow's native Human Input node (P1 spike).

request():  starts the gate flow with the review pack, waits until the job is SUSPENDED, then waits
            until a person decides, either in Langflow (Playground card) or through decide()
            (Approval Inbox / CLI), and maps the branch that ran to a GateDecision.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from ..gates import GateDecision, GateRequest
from .client import LangflowClient, LangflowError, output_of

OnPending = Callable[["PendingGate"], Awaitable[None] | None]


@dataclass
class PendingGate:
    gate: str
    stage: str | None
    round: int
    job_id: str
    request_id: str
    flow_id: str
    allowed: tuple[str, ...]
    summary: str
    notes: dict[str, Any] = field(default_factory=dict)


def review_pack(req: GateRequest) -> str:
    lines = [f"{req.gate} · round {req.round}" + (f" · stage {req.stage}" if req.stage else ""), "", req.summary]
    if req.artifacts:
        lines += ["", "Artifacts (sha256):", *(f"- {name}: {digest[:12]}" for name, digest in sorted(req.artifacts.items()))]
    lines += ["", "Decide: " + " / ".join(a.replace("_", " ") for a in req.allowed)]
    return "\n".join(lines)


class LangflowGates:
    def __init__(self, client: LangflowClient, flows: dict[tuple[str, ...], str], on_pending: OnPending | None = None,
                 timeout_s: float | None = None, reviewer: str = "langflow"):
        """flows maps an allowed-decisions tuple to a gate flow id, e.g.
        {("approve", "request_changes", "reject"): stage_flow_id, ("raise_budget", "stop"): budget_flow_id}."""
        self._client = client
        self._flows = flows
        self._on_pending = on_pending
        self._timeout = timeout_s
        self._reviewer = reviewer
        self.pending: dict[str, PendingGate] = {}

    async def request(self, req: GateRequest) -> GateDecision:
        flow_id = self._flows.get(tuple(req.allowed))
        if flow_id is None:
            raise LangflowError(f"no gate flow for decisions {req.allowed}")
        job = await self._client.start(flow_id, input_value=review_pack(req),
                                       session_id=f"gate-{req.gate}-r{req.round}-{uuid.uuid4().hex[:8]}")
        status = await self._client.wait(job, {"suspended"}, timeout=120)
        if str(status.get("status", "")).lower() != "suspended":
            raise LangflowError(f"{req.gate}: gate job {job} did not pause (status {status.get('status')})")
        entry = next((p for p in await self._client.pending(flow_id) if str(p.get("job_id")) == job), None)
        if entry is None:
            raise LangflowError(f"{req.gate}: gate job {job} is suspended but not listed as pending")
        pending = PendingGate(req.gate, req.stage, req.round, job, entry["request_id"], flow_id, tuple(req.allowed), req.summary)
        self.pending[job] = pending
        if self._on_pending:
            maybe = self._on_pending(pending)
            if maybe is not None:
                await maybe

        final = await self._client.wait(job, timeout=self._timeout)
        self.pending.pop(job, None)
        if str(final.get("status", "")).lower() != "completed":
            raise LangflowError(f"{req.gate}: gate job {job} ended {final.get('status')!r}")
        source, _ = output_of(final)
        action = (source or "").removeprefix("out_")
        if action not in req.allowed:
            raise LangflowError(f"{req.gate}: unexpected branch {source!r}")
        return GateDecision(action, reviewer=pending.notes.get("reviewer", self._reviewer),
                            comment=pending.notes.get("comment", ""), data=pending.notes.get("data", {}))

    async def decide(self, job_id: str, decision: str, comment: str = "", reviewer: str = "inbox",
                     data: dict[str, Any] | None = None) -> None:
        """Resume a waiting gate (Approval Inbox / CLI path); comment and data travel with the decision."""
        pending = self.pending.get(job_id)
        if pending is None:
            raise LangflowError(f"no pending gate for job {job_id}")
        if decision not in pending.allowed:
            raise LangflowError(f"{pending.gate}: {decision!r} not in {pending.allowed}")
        pending.notes.update(comment=comment, reviewer=reviewer, data=data or {})
        await self._client.resume(job_id, pending.request_id, decision, comment)
