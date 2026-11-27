"""Platform configuration (blueprint §16.5): config/gates.yaml, orchestration.yaml, subagents.yaml.

PolicyGates wraps any GateService: it narrows the decisions offered to what gates.yaml allows, names the reviewer
role in the request, and refuses a decision from someone who does not hold that role (when roles list people).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .gates import GateDecision, GateRequest, GateService

CONFIG = Path(__file__).resolve().parents[1] / "config"


def _load(name: str, root: Path | None = None) -> dict[str, Any]:
    path = (root or CONFIG) / name
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {} if path.exists() else {}


@dataclass(frozen=True)
class GatePolicy:
    roles: dict[str, list[str]]
    gates: dict[str, dict[str, Any]]
    defaults: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, root: Path | None = None) -> GatePolicy:
        data = _load("gates.yaml", root)
        return cls(data.get("roles", {}), data.get("gates", {}), data.get("defaults", {}))

    def _gate(self, gate: str) -> dict[str, Any]:
        return {**self.defaults, **self.gates.get(gate, {})}

    def role(self, gate: str) -> list[str]:
        role = self._gate(gate).get("role", [])
        return [role] if isinstance(role, str) else list(role)

    def decisions(self, gate: str, offered: tuple[str, ...]) -> tuple[str, ...]:
        """Decisions offered by the stage, narrowed to gates.yaml when the gate lists its own."""
        configured = self.gates.get(gate, {}).get("decisions")
        if not configured:
            return offered
        narrowed = tuple(d for d in offered if d in configured)
        return narrowed or offered

    def waivable(self, gate: str) -> bool:
        return bool(self._gate(gate).get("waivable", False))

    def may_decide(self, gate: str, reviewer: str) -> bool:
        people = {p for r in self.role(gate) for p in self.roles.get(r, [])}
        return not people or "me" in people or reviewer in people


class PolicyGates:
    def __init__(self, inner: GateService, policy: GatePolicy | None = None):
        self._inner, self.policy = inner, policy or GatePolicy.load()

    async def request(self, req: GateRequest) -> GateDecision:
        allowed = self.policy.decisions(req.gate, req.allowed)
        roles = self.policy.role(req.gate)
        data = {**req.data, "reviewer_roles": roles, "waivable": self.policy.waivable(req.gate)}
        decision = await self._inner.request(GateRequest(req.gate, req.stage, req.round, req.summary, req.artifacts, allowed, data))
        if not self.policy.may_decide(req.gate, decision.reviewer):
            raise PermissionError(f"{req.gate}: {decision.reviewer} does not hold the role {', '.join(roles)}")
        if decision.data.get("waivers") and not self.policy.waivable(req.gate):
            raise ValueError(f"{req.gate}: findings cannot be waived at this gate (config/gates.yaml)")
        return decision


@dataclass(frozen=True)
class Orchestration:
    data: dict[str, Any]

    @classmethod
    def load(cls, root: Path | None = None) -> Orchestration:
        return cls(_load("orchestration.yaml", root))

    def get(self, phase: str, key: str, default: Any = None) -> Any:
        return self.data.get("phases", {}).get(phase, {}).get(key, self.data.get(key, default))

    def scheduler_kwargs(self, phase: str) -> dict[str, Any]:
        return {"max_parallel": int(self.get(phase, "max_parallel_tasks", 4)), "max_attempts": int(self.get(phase, "max_attempts", 2)),
                "max_change_rounds": int(self.get(phase, "max_change_rounds", 3))}

    def budget(self, phase: str, default: float) -> float:
        return float(self.data.get("budgets_usd", {}).get(phase, default))


@dataclass(frozen=True)
class SubagentPolicy:
    depth: int = 1
    max_per_agent: int = 4
    own_branches: bool = False
    branch_pattern: str = "{topic}--{agent}-{skill}"
    splits: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def load(cls, root: Path | None = None) -> SubagentPolicy:
        d = _load("subagents.yaml", root)
        return cls(int(d.get("depth", 1)), int(d.get("max_per_agent", 4)), bool(d.get("own_branches", False)),
                   d.get("branch_pattern", cls.branch_pattern), {k: list(v) for k, v in (d.get("splits") or {}).items()})

    def check(self, agent: str, skills: list[str]) -> list[str]:
        problems = []
        if self.depth != 1:
            problems.append(f"subagents.yaml depth must be 1 (got {self.depth})")
        if len(skills) > self.max_per_agent:
            problems.append(f"{agent}: {len(skills)} sub-agents exceed max_per_agent {self.max_per_agent}")
        return problems
