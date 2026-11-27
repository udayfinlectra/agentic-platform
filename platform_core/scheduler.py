"""Scheduler (blueprint §4): run an approved task DAG with parallel tasks and stage gates.

Rules
- A task is ready when its dependencies are done and, for every dependency in another stage,
  that stage's gate is approved. Ready tasks start in parallel up to max_parallel.
- When every task of a stage is done, the stage's gate opens. The gate blocks only stages that
  depend on it; other tasks keep running.
- Gate decisions: approve -> dependents may start; request_changes -> the stage's tasks rerun with
  the reviewer's comment as feedback (up to max_change_rounds); reject -> the run stops.
- A failing task retries (max_attempts) with the error as feedback; then the run fails.
- Each task reserves its budget before starting; if the run budget would be exceeded the
  exception gate E1 opens (raise_budget with data.amount, or stop).
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from governance.contracts import check_contract

from .gates import GateDecision, GateRequest, GateService
from .runstore import RunStore


class PlanError(ValueError):
    pass


@dataclass(frozen=True)
class StageSpec:
    name: str
    gate: str | None
    title: str = ""


@dataclass(frozen=True)
class TaskSpec:
    id: str
    stage: str
    agent_id: str
    depends_on: tuple[str, ...] = ()
    budget_usd: float = 0.0
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RunPlan:
    run_id: str
    budget_usd: float
    stages: tuple[StageSpec, ...]
    tasks: tuple[TaskSpec, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunPlan:
        result = check_contract("run_plan", data)
        if not result.ok:
            raise PlanError("run_plan does not match its contract: " + "; ".join(result.errors))
        plan = cls(
            run_id=data["run_id"],
            budget_usd=float(data["budget_usd"]),
            stages=tuple(StageSpec(s["name"], s.get("gate"), s.get("title", "")) for s in data["stages"]),
            tasks=tuple(
                TaskSpec(t["id"], t["stage"], t["agent_id"], tuple(t.get("depends_on", ())), float(t.get("budget_usd", 0.0)),
                         {k: v for k, v in t.items() if k in ("file_scope", "skills")})
                for t in data["tasks"]
            ),
        )
        plan.validate()
        return plan

    def validate(self) -> None:
        stages = {s.name for s in self.stages}
        ids = [t.id for t in self.tasks]
        if len(set(ids)) != len(ids):
            raise PlanError("duplicate task ids")
        gates = [s.gate for s in self.stages if s.gate]
        if len(set(gates)) != len(gates):
            raise PlanError("a gate is used by more than one stage")
        known = set(ids)
        for task in self.tasks:
            if task.stage not in stages:
                raise PlanError(f"task {task.id} uses unknown stage {task.stage}")
            missing = set(task.depends_on) - known
            if missing:
                raise PlanError(f"task {task.id} depends on unknown tasks {sorted(missing)}")
        for stage in stages:
            if not any(t.stage == stage for t in self.tasks):
                raise PlanError(f"stage {stage} has no tasks")
        # cycle check (Kahn)
        indegree = {t.id: len(t.depends_on) for t in self.tasks}
        children: dict[str, list[str]] = defaultdict(list)
        for task in self.tasks:
            for dep in task.depends_on:
                children[dep].append(task.id)
        queue = [i for i, d in indegree.items() if d == 0]
        seen = 0
        while queue:
            node = queue.pop()
            seen += 1
            for child in children[node]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    queue.append(child)
        if seen != len(self.tasks):
            raise PlanError("task dependencies contain a cycle")


@dataclass(frozen=True)
class TaskContext:
    run_id: str
    task: TaskSpec
    attempt: int
    feedback: str | None


@dataclass(frozen=True)
class TaskOutcome:
    cost_usd: float = 0.0
    artifacts: dict[str, Any] = field(default_factory=dict)
    summary: str = ""


Executor = Callable[[TaskContext], Awaitable[TaskOutcome]]


@dataclass
class RunResult:
    status: str  # completed | rejected | failed | stopped
    reason: str
    spent_usd: float
    budget_usd: float
    tasks: dict[str, str]
    stages: dict[str, str]
    max_concurrency: int


class Scheduler:
    def __init__(self, plan: RunPlan, executor: Executor, gates: GateService, store: RunStore | None = None,
                 max_parallel: int = 4, max_attempts: int = 2, max_change_rounds: int = 3,
                 on_event: Callable[[dict[str, Any]], None] | None = None,
                 on_stage_approved: Callable[[str, GateDecision | None], Awaitable[None] | None] | None = None):
        self._on_stage_approved = on_stage_approved
        self.plan = plan
        self._execute = executor
        self._gates = gates
        self._store = store
        self._max_parallel = max_parallel
        self._max_attempts = max_attempts
        self._max_change_rounds = max_change_rounds
        self._on_event = on_event
        self._tasks = {t.id: t for t in plan.tasks}
        self._stage_of = {t.id: t.stage for t in plan.tasks}
        self._stage_specs = {s.name: s for s in plan.stages}
        self._stage_tasks: dict[str, list[str]] = defaultdict(list)
        for t in plan.tasks:
            self._stage_tasks[t.stage].append(t.id)

    async def _approved(self, stage: str, decision: GateDecision | None) -> str | None:
        """Run the on_stage_approved hook; return an error message if it fails."""
        self._event("stage_approved", stage=stage, gate=self._stage_specs[stage].gate)
        if self._on_stage_approved is None:
            return None
        try:
            maybe = self._on_stage_approved(stage, decision)
            if maybe is not None:
                await maybe
        except Exception as exc:  # noqa: BLE001 - a failing hook fails the run with its message
            return f"after approving {stage}: {exc}"
        return None

    def _event(self, kind: str, **data: Any) -> None:
        event = {"event": kind, "run_id": self.plan.run_id, **data}
        if self._store:
            self._store.append_event(event)
        if self._on_event:
            self._on_event(event)

    async def run(self) -> RunResult:
        status = {tid: "pending" for tid in self._tasks}
        attempts = dict.fromkeys(self._tasks, 0)
        feedback: dict[str, str | None] = dict.fromkeys(self._tasks)
        summaries: dict[str, str] = {}
        stage_status = {name: "open" for name in self._stage_specs}
        rounds = dict.fromkeys(self._stage_specs, 0)
        artifacts: dict[str, dict[str, str]] = defaultdict(dict)  # stage -> artifact -> sha
        budget, spent, reserved = self.plan.budget_usd, 0.0, 0.0
        running: dict[asyncio.Task, tuple[str, str]] = {}  # asyncio task -> (kind, key)
        budget_gate_open = False
        peak = 0

        def ready(tid: str) -> bool:
            task = self._tasks[tid]
            if status[tid] != "pending":
                return False
            for dep in task.depends_on:
                if status[dep] != "done":
                    return False
                dep_stage = self._stage_of[dep]
                if dep_stage != task.stage and stage_status[dep_stage] != "approved":
                    return False
            return True

        def running_tasks() -> int:
            return sum(1 for kind, _ in running.values() if kind == "task")

        def open_gate(kind_gate: str, stage: str | None, req: GateRequest) -> None:
            running[asyncio.ensure_future(self._gates.request(req))] = ("gate", stage or kind_gate)
            self._event("gate_opened", gate=req.gate, stage=stage, round=req.round)

        def finish(result_status: str, reason: str) -> RunResult:
            for fut in running:
                fut.cancel()
            for tid, st in status.items():
                if st in ("pending", "running"):
                    status[tid] = "cancelled"
            self._event("run_finished", status=result_status, reason=reason, spent_usd=round(spent, 6))
            if self._store:
                self._store.update_state(status=result_status, reason=reason, spent_usd=round(spent, 6))
            return RunResult(result_status, reason, round(spent, 6), budget, dict(status), dict(stage_status), peak)

        self._event("run_started", tasks=len(self._tasks), budget_usd=budget)
        if self._store:
            self._store.update_state(status="executing")

        while True:
            if all(s == "approved" for s in stage_status.values()):
                return finish("completed", "all stages approved")

            # start ready tasks
            if not budget_gate_open:
                for tid in [t for t in self._tasks if ready(t)]:
                    if running_tasks() >= self._max_parallel:
                        break
                    task = self._tasks[tid]
                    if spent + reserved + task.budget_usd > budget + 1e-9:
                        budget_gate_open = True
                        open_gate("E1", None, GateRequest(
                            gate="E1", stage=None, round=1 + (self._store.gate_rounds("E1") if self._store else 0),
                            summary=f"Task {tid} needs ${task.budget_usd:.2f}; spent ${spent:.2f}, reserved ${reserved:.2f}, budget ${budget:.2f}",
                            allowed=("raise_budget", "stop"), data={"task": tid}))
                        break
                    status[tid] = "running"
                    attempts[tid] += 1
                    reserved += task.budget_usd
                    ctx = TaskContext(self.plan.run_id, task, attempts[tid], feedback[tid])
                    running[asyncio.ensure_future(self._execute(ctx))] = ("task", tid)
                    self._event("task_started", task=tid, stage=task.stage, attempt=attempts[tid])
                peak = max(peak, running_tasks())

            if not running:
                return finish("failed", "deadlock: nothing running, nothing ready")

            done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            for fut in done:
                kind, key = running.pop(fut)

                if kind == "task":
                    task = self._tasks[key]
                    reserved -= task.budget_usd
                    try:
                        outcome: TaskOutcome = fut.result()
                    except Exception as exc:  # noqa: BLE001 - any executor failure is a task failure
                        self._event("task_failed", task=key, attempt=attempts[key], error=str(exc))
                        if attempts[key] < self._max_attempts:
                            status[key], feedback[key] = "pending", f"Previous attempt failed: {exc}"
                            continue
                        status[key] = "failed"
                        return finish("failed", f"task {key} failed after {attempts[key]} attempts: {exc}")
                    spent += outcome.cost_usd
                    summaries[key] = outcome.summary
                    status[key], feedback[key] = "done", None
                    for name, data in outcome.artifacts.items():
                        artifacts[task.stage][name] = self._store.write_artifact(name, data) if self._store else ""
                    self._event("task_done", task=key, cost_usd=outcome.cost_usd, summary=outcome.summary)
                    stage = task.stage
                    if all(status[t] == "done" for t in self._stage_tasks[stage]):
                        gate = self._stage_specs[stage].gate
                        if gate is None:
                            stage_status[stage] = "approved"
                            error = await self._approved(stage, None)
                            if error:
                                return finish("failed", error)
                        else:
                            stage_status[stage] = "awaiting_gate"
                            rounds[stage] += 1
                            open_gate(gate, stage, GateRequest(
                                gate=gate, stage=stage, round=rounds[stage],
                                summary=f"{stage} {self._stage_specs[stage].title}".strip() + f": {len(self._stage_tasks[stage])} task(s) done"
                                + "".join(f"\n- {t}: {summaries[t]}" for t in self._stage_tasks[stage] if summaries.get(t)),
                                artifacts=dict(artifacts[stage])))

                else:  # gate decision
                    decision: GateDecision = fut.result()
                    if key == "E1":
                        budget_gate_open = False
                        self._event("gate_decided", gate="E1", decision=decision.decision)
                        if decision.decision == "raise_budget":
                            budget += float(decision.data.get("amount", 0))
                            continue
                        return finish("stopped", f"stopped at E1: {decision.comment or 'budget exceeded'}")
                    stage = key
                    gate = self._stage_specs[stage].gate
                    self._event("gate_decided", gate=gate, stage=stage, decision=decision.decision, round=rounds[stage])
                    if decision.decision == "approve":
                        stage_status[stage] = "approved"
                        error = await self._approved(stage, decision)
                        if error:
                            return finish("failed", error)
                    elif decision.decision == "request_changes":
                        if rounds[stage] >= self._max_change_rounds:
                            return finish("failed", f"{gate}: {rounds[stage]} change rounds used (E2)")
                        stage_status[stage] = "open"
                        for tid in self._stage_tasks[stage]:
                            status[tid], feedback[tid], attempts[tid] = "pending", decision.comment or "Changes requested", 0
                        artifacts[stage].clear()
                    else:
                        stage_status[stage] = "rejected"
                        return finish("rejected", f"{gate} rejected: {decision.comment}")
