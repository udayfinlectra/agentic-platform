"""The run page shows, for a running phase, each running task with its agent and its skill sub-agents."""

from platform_core import gui_pipeline as N
from platform_core.gates import ScriptedGates
from platform_core.runstore import RunStore
from platform_core.scheduler import RunPlan, Scheduler, TaskOutcome
from platform_core.stages.base import _activity


def test_activity_lists_running_tasks_with_their_skills():
    ev = [{"run_id": "r-build", "event": "run_started", "tasks": 3},
          {"run_id": "r-build", "event": "task_started", "task": "be-1", "stage": "S7", "attempt": 1, "agent": "a05-backend", "at": "2026-01-01T10:00:00"},
          {"run_id": "r-build", "event": "skill_started", "task": "be-1", "agent": "a05-backend", "skill": "sqlalchemy-models"},
          {"run_id": "r-build", "event": "skill_done", "task": "be-1", "agent": "a05-backend", "skill": "sqlalchemy-models"},
          {"run_id": "r-build", "event": "skill_started", "task": "be-1", "agent": "a05-backend", "skill": "fastapi-backend"},
          {"run_id": "r-build", "event": "task_started", "task": "ui-1", "stage": "S9", "attempt": 2},
          {"run_id": "r-build", "event": "task_started", "task": "mw-1", "stage": "S8", "attempt": 1, "agent": "a06-middleware"},
          {"run_id": "r-build", "event": "task_done", "task": "mw-1"},
          {"run_id": "other", "event": "task_started", "task": "x", "stage": "S7"}]
    act = N.phase_activity(ev, "r-build", {"ui-1": "a07-ui"})
    assert [a["task"] for a in act] == ["be-1", "ui-1"] and act[1]["agent"] == "a07-ui" and act[1]["attempt"] == 2
    assert [(s["skill"], s["state"]) for s in act[0]["skills"]] == [("sqlalchemy-models", "done"), ("fastapi-backend", "running")]
    md = N.activity_markdown(act)
    assert "## Running now" in md and "✓ sqlalchemy-models, ⏳ fastapi-backend" in md and "| ui-1 | S9 | a07-ui | 2 |" in md
    assert N.phase_activity([*ev, {"run_id": "r-build", "event": "run_resumed", "tasks": 3}], "r-build") == []  # a restart: nothing runs yet


async def test_the_scheduler_names_the_task_so_skills_are_recorded(tmp_path):
    store = RunStore.create(tmp_path / "runs", "p", need="x", work_type="new_development", topic_branch="feature/x")

    async def execute(ctx):
        note = _activity("a05-backend", "fastapi-backend")  # what SkillRunner.run_skill does around the agent call
        note("skill_started")
        note("skill_done")
        return TaskOutcome(summary="ok")

    plan = RunPlan.from_dict({"run_id": "p-build", "work_type": "new_development", "topic_branch": "feature/x", "budget_usd": 5,
                              "stages": [{"name": "S7", "gate": None}], "tasks": [{"id": "be-1", "stage": "S7", "agent_id": "a05-backend"}]})
    assert (await Scheduler(plan, execute, ScriptedGates(), store=store).run()).status == "completed"
    events = [e for e in store.events() if e["event"] in ("task_started", "skill_started", "skill_done")]
    assert events[0]["agent"] == "a05-backend"
    assert [(e["event"], e["task"], e["skill"]) for e in events[1:]] == [("skill_started", "be-1", "fastapi-backend"),
                                                                        ("skill_done", "be-1", "fastapi-backend")]
    _activity("a", "s")("skill_started")  # outside a scheduler task: nothing happens


async def test_a_failed_task_waits_at_e2_and_retry_continues_while_others_finish(tmp_path):
    from platform_core.gates import GateDecision
    from platform_core.scheduler import ASK_ON_FAILURE
    from platform_core.stages.base import StageFailed

    store = RunStore.create(tmp_path / "runs", "q", need="x", work_type="new_development", topic_branch="feature/x")
    runs = []

    async def execute(ctx):
        runs.append((ctx.task.id, ctx.feedback))
        if ctx.task.id == "be-1" and len([r for r in runs if r[0] == "be-1"]) <= 2:
            raise StageFailed("K03 duplicates: a.py written more than once")
        return TaskOutcome(summary="ok")

    plan = RunPlan.from_dict({"run_id": "q-build", "work_type": "new_development", "topic_branch": "feature/x", "budget_usd": 5,
                              "stages": [{"name": "S7", "gate": None}],
                              "tasks": [{"id": "be-1", "stage": "S7", "agent_id": "a"}, {"id": "be-2", "stage": "S7", "agent_id": "a"}]})
    gates = ScriptedGates({"E2": [GateDecision("retry", reviewer="me", comment="write each file once")]})
    token = ASK_ON_FAILURE.set(True)
    try:
        result = await Scheduler(plan, execute, gates, store=store).run()
    finally:
        ASK_ON_FAILURE.reset(token)
    assert result.status == "completed" and [r[0] for r in runs].count("be-1") == 3 and [r[0] for r in runs].count("be-2") == 1
    e2 = next(r for r in gates.requests if r.gate == "E2")
    assert e2.allowed == ("retry", "stop") and e2.data["task"] == "be-1" and "K03" in e2.summary
    assert runs[-1][1].startswith("write each file once") and "K03" in runs[-1][1]
    stop = ScriptedGates({"E2": [GateDecision("stop", reviewer="me")]})
    runs.clear()
    token = ASK_ON_FAILURE.set(True)
    try:
        failed = await Scheduler(plan, execute, stop, store=None).run()
    finally:
        ASK_ON_FAILURE.reset(token)
    assert failed.status == "failed" and "stopped at E2" in failed.reason
