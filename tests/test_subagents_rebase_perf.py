"""Skill sub-agents on their own branches (§14.2), S15 rebase-and-retest (§9), S14b baseline comparison and G-PERF reasons."""

import json

import pytest

from platform_core.gates import GateDecision, ScriptedGates
from platform_core.scheduler import Scheduler
from platform_core.settings import SubagentPolicy
from platform_core.stages.base import StageFailed
from platform_core.stages.build import build_executor, integrate_on_approval
from platform_core.stages.delivery import Delivery
from tests import test_build_stages as B
from tests import test_delivery as DL
from tests import test_requirements_stage as R


async def test_each_skill_sub_agent_commits_on_its_own_branch(tmp_path):
    store, ws, plan, stage, _ = await B.build_setup(tmp_path)
    stage.subagents = SubagentPolicy(own_branches=True, splits={"a05-backend": ["sqlalchemy-models", "fastapi-backend", "db-migrations"]})
    result = await Scheduler(plan, build_executor(stage), ScriptedGates(), store=store, max_parallel=4,
                             on_stage_approved=integrate_on_approval(store, ws, plan)).run()
    assert result.status == "completed", result.reason
    be = next(t for t in plan.tasks if t.stage == "S7")
    record = store.read_artifact(f"build-{be.id}")
    assert record["subagent_branches"] == [f"feature/initial-setup--a05-{s}" for s in ("sqlalchemy-models", "fastapi-backend", "db-migrations")]
    for branch in record["subagent_branches"]:
        assert branch in ws.branches()
        assert ws.is_merged(branch, record["branch"])  # merged into the task branch
    assert not ws.is_merged(record["branch"], record["subagent_branches"][0])
    assert set(record["files"]) <= set(ws.files_on_topic())
    other = next(t for t in plan.tasks if t.stage == "S9")
    assert store.read_artifact(f"build-{other.id}")["subagent_branches"] == []  # agents without a split commit as before


def test_more_sub_agents_than_allowed_fail_the_task():
    assert SubagentPolicy(max_per_agent=1).check("a05-backend", ["a", "b"])


async def delivered_setup(tmp_path):
    store, ws, caller = await DL.built(tmp_path, DL.review_script())
    return store, ws, Delivery(caller, store, ws, runner=DL.FakeDocker(), http_get=lambda url: 200, coverage_threshold=0)


async def test_rebase_and_retest(tmp_path):
    _store, ws, delivery = await delivered_setup(tmp_path)
    assert delivery.rebase_and_retest("development")["status"] == "up_to_date"
    ws.git("checkout", "-q", "development")
    (ws.repo / "CHANGELOG.md").write_text("# Changes\n", encoding="utf-8")
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "docs: changelog on development")
    result = delivery.rebase_and_retest("development")
    assert result["status"] == "rebased" and result["failures"] == 0 and result["tests"] > 0
    assert "CHANGELOG.md" in ws.files_on_topic()

    ws.git("checkout", "-q", "development")
    (ws.repo / "README.md").write_text("# Conflicting title on development\n", encoding="utf-8")
    ws.git("commit", "-q", "-am", "docs: readme on development")
    ws.git("checkout", "-q", ws.topic)
    (ws.repo / "README.md").write_text("# Conflicting title on the topic\n", encoding="utf-8")
    ws.git("commit", "-q", "-am", "docs: readme on topic")
    with pytest.raises(StageFailed, match="E5"):
        delivery.rebase_and_retest("development")
    assert not (ws.repo / ".git" / "rebase-merge").exists()  # aborted cleanly


@pytest.mark.tools("k6")
async def test_perf_regression_against_the_memory_baseline_needs_a_reason(tmp_path):
    store, ws, delivery = await delivered_setup(tmp_path)
    ws.git("checkout", "-q", ws.topic)
    (ws.repo / ".agentic" / "memory" / "perf-baseline.json").write_text(json.dumps({"p95_ms": 100.0}), encoding="utf-8")
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "docs(memory): baseline")
    store.write_artifact("requirements_approved", {**R.assembled()})
    store.write_artifact("local_env", {"url": "http://127.0.0.1:8000", "project": "p"})

    def k6_runner(cmd, cwd, timeout):
        if cmd[0] == "k6":
            summary = next(c.split("=", 1)[1] for c in cmd if c.startswith("--summary-export="))
            with open(summary, "w", encoding="utf-8") as fh:
                json.dump({"metrics": {"http_req_duration": {"p(95)": 150.0, "avg": 60.0}, "http_req_failed": {"value": 0.0}}}, fh)
            return DL.CommandResult(0, "", "")
        return DL.FakeDocker()(cmd, cwd, timeout)

    delivery.runner = k6_runner
    from platform_core.scheduler import TaskContext, TaskSpec

    outcome = await delivery.perf_test(TaskContext("r", TaskSpec("perf-test", "S14b", "a21-performance"), 1, None))
    report = store.read_artifact("perf_report")
    assert "more than 10 % above the baseline" in report["regression"] and "MISSED" in outcome.summary
    with pytest.raises(ValueError, match="reason"):
        delivery.on_stage_approved("S14b", GateDecision("approve", "lead"))
    delivery.on_stage_approved("S14b", GateDecision("approve", "lead", comment="new report endpoint is heavier; accepted"))
