import asyncio
import time

import pytest

from platform_core.gates import GateDecision, RecordingGates, ScriptedGates
from platform_core.runstore import RunStore
from platform_core.scheduler import PlanError, RunPlan, Scheduler, TaskOutcome

APPROVE = GateDecision("approve", reviewer="tester")


def feature_plan(budget=10.0, task_budget=0.5):
    """W2-like DAG: URS -> REQ -> ARCH -> PLAN, then UX / Backend(2) / Tests in parallel, UI after UX, MW after Backend."""
    stages = [("S2", "G-URS"), ("S3", "G-REQ"), ("S4", "G-ARCH"), ("S5", "G-PLAN"), ("S6", "G-UX"),
              ("S7", "G-BE"), ("S8", "G-MW"), ("S9", "G-UI"), ("S10", "G-TESTS")]
    tasks = [
        ("urs", "S2", "a01-urs-author", []), ("req", "S3", "a03-requirements", ["urs"]),
        ("arch", "S4", "a18-architect", ["req"]), ("plan", "S5", "a00-planner", ["arch"]),
        ("ux", "S6", "a04-ux", ["plan"]), ("be-leave", "S7", "a05-backend", ["plan"]),
        ("be-notify", "S7", "a05-backend", ["plan"]), ("mw", "S8", "a06-middleware", ["be-leave", "be-notify"]),
        ("ui", "S9", "a07-ui", ["ux"]), ("tests", "S10", "a09-test", ["plan"]),
    ]
    return RunPlan.from_dict({
        "run_id": "run-1", "work_type": "enhancement", "topic_branch": "feature/leave-email", "budget_usd": budget,
        "stages": [{"name": n, "gate": g} for n, g in stages],
        "tasks": [{"id": i, "stage": s, "agent_id": a, "depends_on": d, "budget_usd": task_budget} for i, s, a, d in tasks],
    })


def recording_executor(delay=0.0, cost=0.1, fail=None):
    log = []

    async def execute(ctx):
        log.append(("start", ctx.task.id, ctx.attempt, ctx.feedback, time.monotonic()))
        await asyncio.sleep(delay)
        if fail and fail(ctx):
            raise RuntimeError(f"boom {ctx.task.id}")
        log.append(("end", ctx.task.id, time.monotonic()))
        return TaskOutcome(cost_usd=cost, artifacts={ctx.task.id: {"by": ctx.task.agent_id, "attempt": ctx.attempt}})

    return execute, log


def order(log):
    return [entry[1] for entry in log if entry[0] == "start"]


async def test_full_run_completes_and_respects_dependencies():
    execute, log = recording_executor()
    result = await Scheduler(feature_plan(), execute, ScriptedGates()).run()
    assert result.status == "completed" and set(result.tasks.values()) == {"done"}
    starts = order(log)
    for before, after in [("urs", "req"), ("req", "arch"), ("arch", "plan"), ("plan", "be-leave"),
                          ("be-leave", "mw"), ("be-notify", "mw"), ("ux", "ui")]:
        assert starts.index(before) < starts.index(after)
    assert result.spent_usd == pytest.approx(1.0)


async def test_parallel_stages_run_concurrently():
    execute, _log = recording_executor(delay=0.2)
    t0 = time.monotonic()
    result = await Scheduler(feature_plan(), execute, ScriptedGates(), max_parallel=6).run()
    elapsed = time.monotonic() - t0
    assert result.max_concurrency >= 4  # ux, be-leave, be-notify, tests together after G-PLAN
    # 4 sequential design tasks + 1 parallel wave + 1 dependent wave = ~6 * 0.2 s, far below 10 * 0.2 s
    assert elapsed < 1.7


async def test_max_parallel_is_respected():
    execute, _ = recording_executor(delay=0.05)
    result = await Scheduler(feature_plan(), execute, ScriptedGates(), max_parallel=2).run()
    assert result.status == "completed" and result.max_concurrency <= 2


async def test_gate_blocks_only_its_dependents():
    """While G-UX waits for a person, backend and middleware keep going; only UI waits."""
    gates = ScriptedGates()
    original = gates.request

    async def slow_ux(req):
        if req.gate == "G-UX":
            await asyncio.sleep(0.5)  # the reviewer takes a while on UX
        return await original(req)

    gates.request = slow_ux
    events = []
    execute, _ = recording_executor(delay=0.02)
    result = await Scheduler(feature_plan(), execute, gates, max_parallel=6, on_event=events.append).run()
    assert result.status == "completed"

    def index(kind, **match):
        return next(i for i, e in enumerate(events) if e["event"] == kind and all(e.get(k) == v for k, v in match.items()))

    ux_decided = index("gate_decided", gate="G-UX")
    assert index("task_started", task="mw") < ux_decided  # middleware did not wait for UX
    assert index("gate_decided", gate="G-BE") < ux_decided
    assert index("task_started", task="ui") > ux_decided  # UI did


async def test_request_changes_reruns_the_stage_with_feedback():
    gates = ScriptedGates({"G-ARCH": [GateDecision("request_changes", comment="Add an audit-log component"), APPROVE]})
    execute, log = recording_executor()
    result = await Scheduler(feature_plan(), execute, gates).run()
    arch_runs = [e for e in log if e[0] == "start" and e[1] == "arch"]
    assert result.status == "completed" and len(arch_runs) == 2
    assert arch_runs[1][3] == "Add an audit-log component"
    assert [r.round for r in gates.requests if r.gate == "G-ARCH"] == [1, 2]


async def test_too_many_change_rounds_fail_the_run():
    gates = ScriptedGates({"G-URS": [GateDecision("request_changes", comment="again")] * 5})
    execute, _ = recording_executor()
    result = await Scheduler(feature_plan(), execute, gates, max_change_rounds=2).run()
    assert result.status == "failed" and "E2" in result.reason


async def test_reject_stops_the_run_and_cancels_downstream():
    gates = ScriptedGates({"G-REQ": [GateDecision("reject", comment="wrong scope")]})
    execute, log = recording_executor()
    result = await Scheduler(feature_plan(), execute, gates).run()
    assert result.status == "rejected" and "wrong scope" in result.reason
    assert "arch" not in order(log) and result.tasks["arch"] == "cancelled"


async def test_failing_task_retries_with_feedback_then_succeeds():
    execute, log = recording_executor(fail=lambda ctx: ctx.task.id == "ux" and ctx.attempt == 1)
    result = await Scheduler(feature_plan(), execute, ScriptedGates(), max_attempts=2).run()
    ux = [e for e in log if e[0] == "start" and e[1] == "ux"]
    assert result.status == "completed" and len(ux) == 2 and "boom ux" in ux[1][3]


async def test_failing_task_exhausts_attempts():
    execute, _ = recording_executor(fail=lambda ctx: ctx.task.id == "req")
    result = await Scheduler(feature_plan(), execute, ScriptedGates(), max_attempts=2).run()
    assert result.status == "failed" and "req failed after 2 attempts" in result.reason


async def test_budget_gate_raise_then_continue():
    gates = ScriptedGates({"E1": [GateDecision("raise_budget", data={"amount": 10})]})
    execute, _ = recording_executor(cost=0.5)
    result = await Scheduler(feature_plan(budget=2.0, task_budget=0.5), execute, gates).run()
    assert result.status == "completed" and result.budget_usd == 12.0
    assert any(r.gate == "E1" for r in gates.requests)


async def test_budget_gate_stop():
    gates = ScriptedGates({"E1": [GateDecision("stop", comment="too expensive")]})
    execute, _ = recording_executor(cost=0.5)
    result = await Scheduler(feature_plan(budget=1.0, task_budget=0.5), execute, gates).run()
    assert result.status == "stopped" and "too expensive" in result.reason


async def test_run_store_records_events_artifacts_and_approvals(tmp_path):
    store = RunStore.create(tmp_path, "run-1", work_type="enhancement")
    gates = RecordingGates(ScriptedGates(), store)
    execute, _ = recording_executor()
    result = await Scheduler(feature_plan(), execute, gates, store=store).run()
    assert result.status == "completed" and store.load_state()["status"] == "completed"
    assert store.read_artifact("arch") == {"by": "a18-architect", "attempt": 1}
    decision = (store.path / "approvals" / "G-ARCH-decision-r1.json").read_text(encoding="utf-8")
    assert '"decision": "approve"' in decision and store.artifact_hash("arch") in decision
    kinds = [e["event"] for e in store.events()]
    assert kinds[0] == "run_started" and kinds[-1] == "run_finished" and kinds.count("gate_decided") == 9


def test_plan_validation():
    base = {"run_id": "r", "work_type": "enhancement", "topic_branch": "feature/x", "budget_usd": 1,
            "stages": [{"name": "S2", "gate": "G-URS"}], "tasks": [{"id": "a", "stage": "S2", "agent_id": "x"}]}
    RunPlan.from_dict(base)
    with pytest.raises(PlanError, match="contract"):
        RunPlan.from_dict({**base, "work_type": "chore"})
    with pytest.raises(PlanError, match="unknown tasks"):
        RunPlan.from_dict({**base, "tasks": [{"id": "a", "stage": "S2", "agent_id": "x", "depends_on": ["zz"]}]})
    with pytest.raises(PlanError, match="cycle"):
        RunPlan.from_dict({**base, "tasks": [{"id": "a", "stage": "S2", "agent_id": "x", "depends_on": ["b"]},
                                             {"id": "b", "stage": "S2", "agent_id": "x", "depends_on": ["a"]}]})
    with pytest.raises(PlanError, match="unknown stage"):
        RunPlan.from_dict({**base, "tasks": [{"id": "a", "stage": "S9", "agent_id": "x"}]})
