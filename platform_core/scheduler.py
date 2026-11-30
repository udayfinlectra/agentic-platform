"""Scheduler (blueprint §4): run an approved task DAG with parallel tasks and stage gates.

Rules
- A task is ready when its dependencies are done and, for every dependency in another stage,
  that stage's gate is approved. Ready tasks start in parallel up to max_parallel.
- When every task of a stage is done, the stage's gate opens. The gate blocks only stages that
  depend on it; other tasks keep running.
- Gate decisions: approve -> dependents may start; request_changes -> the stage's tasks rerun with
  the reviewer's comment as feedback (up to max_change_rounds); reject -> the run stops.
- A failing task retries (max_attempts) with the error as feedback; then the run fails. An error with retry = False
  (e.g. the same tests failing again, Docker not running, a critical security finding) fails at once: running it again
  unchanged cannot help.
- gate_options(stage) may narrow a stage gate's decisions and add data for the reviewer (e.g. no approve while tests
  fail; the build tasks a send_back would reopen).
- send_back (G-REVIEW, G-TESTRUN): the run ends with status "sent_back" and the decision is kept in the run state
  (send_back); the caller reopens build tasks and runs the phase again (platform_core.phases.deliver_with_send_back).
- Each task reserves its budget before starting; if the run budget would be exceeded the
  exception gate E1 opens (raise_budget with data.amount, or stop). What was spent is what the
  LLM ledger recorded for this run (failed attempts included), not only what finished tasks
  reported, so retries and long tasks cannot run past the budget unnoticed.
- resume=True continues an earlier run of the same plan from its events: finished tasks and
  approved stages are kept (their gates are not asked again), a stage whose tasks are all done
  asks its gate again, and only unfinished tasks run. A "tasks_reopened" event (send back to Build) makes those tasks
  pending again with feedback; a "plan_reset" event starts the plan over (finished work is redone, spend is kept).
- stop_requested() is checked every poll_s seconds; when it returns a reason the run stops at
  once: running tasks are cancelled (they run again on resume) and nothing new starts. A
  cancelled run (e.g. its Langflow job is stopped) cancels its running tasks too.
"""

from __future__ import annotations

import asyncio
import contextvars
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from governance.contracts import check_contract

from .gates import GateDecision, GateRequest, GateService
from .runstore import RunStore

# The task a coroutine is running for: (run store, plan run id, task id). Set per task by the scheduler; stages read it to
# record which skill sub-agent is working (stages/base.py), so the run page shows sub-agent progress.
CURRENT_TASK: contextvars.ContextVar[tuple[Any, str, str] | None] = contextvars.ContextVar("current_task", default=None)


# When true (set by the GUI pipeline for its phases), a task that used up its attempts does not end the run: the exception gate
# E2 asks the person to retry it (with a comment for the agents) or stop, while the other tasks keep running.
ASK_ON_FAILURE: contextvars.ContextVar[bool] = contextvars.ContextVar("ask_on_failure", default=False)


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
    status: str  # completed | rejected | failed | stopped | sent_back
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
                 on_stage_approved: Callable[[str, GateDecision | None], Awaitable[None] | None] | None = None,
                 resume: bool = False, stop_requested: Callable[[], str | None] | None = None, poll_s: float = 2.0,
                 gate_options: Callable[[str], tuple[tuple[str, ...] | None, dict[str, Any]]] | None = None):
        self._gate_options = gate_options
        self._on_stage_approved = on_stage_approved
        self._resume = resume
        self._stop_requested = stop_requested
        self._poll_s = poll_s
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

    async def _in_task(self, ctx: TaskContext) -> TaskOutcome:
        """Run one task with CURRENT_TASK set (each task is its own asyncio task, so the value is the task's own)."""
        CURRENT_TASK.set((self._store, self.plan.run_id, ctx.task.id))
        return await self._execute(ctx)

    def _event(self, kind: str, **data: Any) -> None:
        event = {"event": kind, "run_id": self.plan.run_id, **data}
        if self._store:
            self._store.append_event(event)
        if self._on_event:
            self._on_event(event)

    def _ledger_spent(self) -> float | None:
        """What the LLM ledger (runs/ledger.jsonl, next to the run folders) recorded for this run; None without a ledger."""
        if not self._store:
            return None
        from .llm.ledger import spent_for

        return spent_for(self._store.path.parent / "ledger.jsonl", self.plan.run_id)

    def _replay(self, status: dict[str, str], feedback: dict[str, str | None], summaries: dict[str, str],
                stage_status: dict[str, str], rounds: dict[str, int], artifacts: dict[str, dict[str, str]]) -> tuple[float, float]:
        """Rebuild the state of an earlier run of this plan from its events. Returns (cost of finished tasks, budget added at E1)."""
        cost, added = 0.0, 0.0
        written: dict[str, dict[str, str]] = {}  # task -> the artifacts it wrote
        for e in (self._store.events() if self._store else []):
            if e.get("run_id") != self.plan.run_id:
                continue
            kind, stage = e.get("event"), e.get("stage")
            if kind == "plan_reset":  # start over (send back to Build): finished work is redone, what it cost stays spent
                for tid in status:
                    status[tid], feedback[tid] = "pending", e.get("feedback")
                summaries.clear()
                for name in stage_status:
                    stage_status[name] = "open"
                    artifacts[name].clear()
            elif kind == "tasks_reopened":
                for tid in e.get("tasks") or []:
                    if tid in status:
                        status[tid], feedback[tid] = "pending", (e.get("feedback") or {}).get(tid) or "Sent back to Build"
                        stage_status[self._stage_of[tid]] = "open"
                        for name in written.pop(tid, {}):
                            artifacts[self._stage_of[tid]].pop(name, None)
            elif kind == "task_done" and e.get("task") in status:
                tid = e["task"]
                status[tid], feedback[tid], summaries[tid] = "done", None, e.get("summary", "")
                written[tid] = dict(e.get("artifacts") or {})
                artifacts[self._stage_of[tid]].update(written[tid])
                cost += float(e.get("cost_usd") or 0)
            elif kind == "gate_opened" and stage in rounds:
                rounds[stage] = max(rounds[stage], int(e.get("round") or 0))
            elif kind == "gate_decided" and e.get("gate") == "E1" and e.get("decision") == "raise_budget":
                added += float(e.get("amount") or 0)
            elif kind == "gate_decided" and stage in stage_status:
                if e.get("decision") == "approve":
                    stage_status[stage] = "approved"
                elif e.get("decision") in ("request_changes", "send_back"):
                    stage_status[stage] = "open"
                    for tid in self._stage_tasks[stage]:
                        status[tid], feedback[tid] = "pending", "Changes requested at the stage gate"
                    artifacts[stage].clear()
                elif e.get("decision") == "reject":
                    stage_status[stage] = "rejected"
            elif kind == "stage_approved" and stage in stage_status:  # a stage without a gate
                stage_status[stage] = "approved"
        return cost, added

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
        failure: dict[str, str] = {}  # task -> why it failed, while its E2 gate waits
        e2_rounds = [self._store.gate_rounds("E2") if self._store else 0]

        def next_e2_round() -> int:  # two tasks may fail before the first request is written
            e2_rounds[0] = max(e2_rounds[0], self._store.gate_rounds("E2") if self._store else 0) + 1
            return e2_rounds[0]
        peak = 0
        resumed = False
        if self._resume:
            spent, added = self._replay(status, feedback, summaries, stage_status, rounds, artifacts)
            budget += added
            resumed = any(s == "done" for s in status.values()) or any(v != "open" for v in stage_status.values())

        def actual_spent() -> float:
            """The larger of what finished tasks reported and what the LLM ledger recorded for this run."""
            ledger = self._ledger_spent()
            return max(spent, ledger) if ledger is not None else spent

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
            total = actual_spent()
            self._event("run_finished", status=result_status, reason=reason, spent_usd=round(total, 6))
            if self._store:
                self._store.update_state(status=result_status, reason=reason, spent_usd=round(total, 6))
            return RunResult(result_status, reason, round(total, 6), budget, dict(status), dict(stage_status), peak)

        gate_data: dict[str, dict[str, Any]] = {}  # stage -> data of its open gate request

        async def complete_stage(stage: str) -> str | None:
            """Every task of the stage is done: approve a stage without a gate, or ask its gate. Returns an error message."""
            gate = self._stage_specs[stage].gate
            if gate is None:
                stage_status[stage] = "approved"
                return await self._approved(stage, None)
            stage_status[stage] = "awaiting_gate"
            rounds[stage] += 1
            allowed, data = (None, {})
            if self._gate_options:
                try:
                    allowed, data = self._gate_options(stage)
                except Exception as exc:  # noqa: BLE001 - the gate still opens with the default decisions
                    data = {"gate_options_error": str(exc)[:300]}
            gate_data[stage] = data
            open_gate(gate, stage, GateRequest(
                gate=gate, stage=stage, round=rounds[stage],
                summary=f"{stage} {self._stage_specs[stage].title}".strip() + f": {len(self._stage_tasks[stage])} task(s) done"
                + "".join(f"\n- {t}: {summaries[t]}" for t in self._stage_tasks[stage] if summaries.get(t)),
                artifacts=dict(artifacts[stage]), data=data,
                **({"allowed": tuple(allowed)} if allowed else {})))
            return None

        if any(v == "rejected" for v in stage_status.values()):
            return finish("rejected", "a stage of this run was rejected earlier")
        self._event("run_resumed" if resumed else "run_started", tasks=len(self._tasks), budget_usd=budget,
                    **({"done": sorted(t for t, s in status.items() if s == "done"),
                        "approved": sorted(s for s, v in stage_status.items() if v == "approved")} if resumed else {}))
        if self._store:
            self._store.update_state(status="executing")
        try:
            for stage in self._stage_specs:  # finished before a stop or restart: ask its gate again
                if stage_status[stage] == "open" and all(status[t] == "done" for t in self._stage_tasks[stage]):
                    error = await complete_stage(stage)
                    if error:
                        return finish("failed", error)

            while True:
                if all(s == "approved" for s in stage_status.values()):
                    return finish("completed", "all stages approved")
                reason = self._stop_requested() if self._stop_requested else None
                if reason:
                    return finish("stopped", reason)

                # start ready tasks
                ready_now = [t for t in self._tasks if ready(t)] if not budget_gate_open else []
                if ready_now:
                    now_spent = actual_spent()
                    for tid in ready_now:
                        if running_tasks() >= self._max_parallel:
                            break
                        task = self._tasks[tid]
                        if now_spent + reserved + task.budget_usd > budget + 1e-9:
                            budget_gate_open = True
                            open_gate("E1", None, GateRequest(
                                gate="E1", stage=None, round=1 + (self._store.gate_rounds("E1") if self._store else 0),
                                summary=(f"Task {tid} needs ${task.budget_usd:.2f}; spent ${now_spent:.2f} (LLM ledger), "
                                         f"reserved for running tasks ${reserved:.2f}, budget ${budget:.2f}"),
                                allowed=("raise_budget", "stop"), data={"task": tid, "spent_usd": round(now_spent, 2)}))
                            break
                        status[tid] = "running"
                        attempts[tid] += 1
                        reserved += task.budget_usd
                        ctx = TaskContext(self.plan.run_id, task, attempts[tid], feedback[tid])
                        running[asyncio.ensure_future(self._in_task(ctx))] = ("task", tid)
                        self._event("task_started", task=tid, stage=task.stage, attempt=attempts[tid], agent=task.agent_id)
                    peak = max(peak, running_tasks())

                if not running:
                    return finish("failed", "deadlock: nothing running, nothing ready")

                done, _ = await asyncio.wait(running, timeout=self._poll_s if self._stop_requested else None,
                                             return_when=asyncio.FIRST_COMPLETED)
                for fut in done:
                    kind, key = running.pop(fut)

                    if kind == "task":
                        task = self._tasks[key]
                        reserved -= task.budget_usd
                        try:
                            outcome: TaskOutcome = fut.result()
                        except Exception as exc:  # noqa: BLE001 - any executor failure is a task failure
                            spent += float(getattr(exc, "cost_usd", 0.0) or 0.0)  # failed attempts cost money too
                            self._event("task_failed", task=key, attempt=attempts[key], error=str(exc),
                                        cost_usd=getattr(exc, "cost_usd", None))
                            if attempts[key] < self._max_attempts and getattr(exc, "retry", True):
                                status[key], feedback[key] = "pending", f"Previous attempt failed: {exc}"
                                continue
                            status[key] = "failed"
                            tried = f"after {attempts[key]} attempts" if attempts[key] > 1 else "(not retried: the same run would fail the same way)"
                            failure[key] = f"task {key} failed {tried}: {exc}"
                            if not ASK_ON_FAILURE.get():
                                return finish("failed", failure[key])
                            open_gate("E2", None, GateRequest(  # the person decides; other tasks keep running meanwhile
                                gate="E2", stage=None, round=next_e2_round(),
                                summary=(f"Task {key} ({task.agent_id}, {task.stage}) failed {tried}.\n{str(exc)[:1800]}\n\n"
                                         "Retry runs the task again with this error (and your comment) as guidance; finished "
                                         "tasks are kept. Stop ends the phase here; Resume can continue later."),
                                allowed=("retry", "stop"), data={"task": key, "error": str(exc)[:4000]}))
                            running[next(f for f, v in running.items() if v == ("gate", "E2"))] = ("gate", f"E2:{key}")
                            continue
                        spent += outcome.cost_usd
                        summaries[key] = outcome.summary
                        status[key], feedback[key] = "done", None
                        written = {}
                        for name, data in outcome.artifacts.items():
                            written[name] = self._store.write_artifact(name, data) if self._store else ""
                        artifacts[task.stage].update(written)
                        self._event("task_done", task=key, cost_usd=outcome.cost_usd, summary=outcome.summary, artifacts=written)
                        stage = task.stage
                        if all(status[t] == "done" for t in self._stage_tasks[stage]):
                            error = await complete_stage(stage)
                            if error:
                                return finish("failed", error)

                    else:  # gate decision
                        decision: GateDecision = fut.result()
                        if key.startswith("E2:"):
                            tid = key[3:]
                            self._event("gate_decided", gate="E2", task=tid, decision=decision.decision)
                            if decision.decision != "retry":
                                return finish("failed", failure.get(tid, f"task {tid} failed") + f" (stopped at E2: {decision.comment or 'no retry'})")
                            status[tid], attempts[tid] = "pending", 0
                            feedback[tid] = (f"{decision.comment}\n\n" if decision.comment else "") + f"Previous attempts failed: {failure.pop(tid, '')}"
                            continue
                        if key == "E1":
                            budget_gate_open = False
                            amount = float(decision.data.get("amount", 0) or 0)
                            self._event("gate_decided", gate="E1", decision=decision.decision,
                                        **({"amount": amount} if decision.decision == "raise_budget" else {}))
                            if decision.decision == "raise_budget":
                                budget += amount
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
                        elif decision.decision == "send_back":
                            data = gate_data.get(stage, {})
                            tasks = [t for t in (decision.data.get("tasks") or data.get("suggested_tasks") or []) if t]
                            back = {"gate": gate, "stage": stage, "tasks": tasks, "comment": decision.comment,
                                    "reviewer": decision.reviewer, "task_problems": data.get("task_problems", {})}
                            if self._store:
                                self._store.update_state(send_back=back)
                            return finish("sent_back", f"{gate}: sent back to Build ({', '.join(tasks) or 'no tasks named'})"
                                          + (f": {decision.comment}" if decision.comment else ""))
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
        except asyncio.CancelledError:  # e.g. the Langflow job was stopped: do not leave LLM calls running and spending
            for fut in running:
                fut.cancel()
            self._event("run_finished", status="stopped", reason="cancelled", spent_usd=round(actual_spent(), 6))
            if self._store:
                self._store.update_state(status="stopped", reason="cancelled")
            raise
