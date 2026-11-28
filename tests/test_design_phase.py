"""The whole design phase S2 -> S5 in one scheduler run, with all four gates, offline."""

import json

from platform_core.gates import GateDecision, ScriptedGates
from platform_core.pipeline import build_plan, design_plan, run_design_phase
from platform_core.runstore import RunStore
from platform_core.scheduler import Scheduler, TaskOutcome
from platform_core.stages.callers import GatewayCaller
from tests import test_architecture_stage as A
from tests import test_plan_stage as P
from tests import test_requirements_stage as R
from tests import test_urs_stage as U


def full_script():
    urs_script, _ = U.scripted()
    req_script, _ = R.scripted()
    arch_script, _ = A.scripted()
    plan_script, _ = P.scripted([lambda sk: P.refinement_for(sk)])

    def script(call):
        if "# Skill: task-dag-planning" in call.system:
            return plan_script(call)
        if any(f"# Skill: {s}" in call.system for s in A.OUTPUT):
            return arch_script(call)
        if "# Skill: requirements-analysis" in call.system or "# Skill: acceptance-criteria" in call.system:
            return req_script(call)
        return urs_script(call)

    return script


async def test_design_phase_end_to_end(tmp_path):
    store = RunStore.create(tmp_path, "run-0001", need=U.NEED, work_type="new_development", topic_branch="feature/initial-setup")
    reviewer = ScriptedGates({
        "G-URS": [GateDecision("approve", reviewer="po", data={"answers": {"OQ-001": "Yes, until approved", "OQ-002": "7 years"}})],
        "G-REQ": [GateDecision("approve", reviewer="po")],
        "G-ARCH": [GateDecision("request_changes", comment="Name the audit approach"), GateDecision("approve", reviewer="tl")],
        "G-PLAN": [GateDecision("approve", reviewer="tl", data={"budget_usd": 12})],
    })
    result = await run_design_phase(U.NEED, GatewayCaller(R.gateway_with(full_script())), reviewer, store, build_budget=10.0)

    assert result.status == "completed", result.reason
    assert [r.gate for r in reviewer.requests] == ["G-URS", "G-REQ", "G-STACK", "G-ARCH", "G-ARCH", "G-PLAN"]
    assert store.read_artifact("stack_and_skills_approved")["stack"]["name"] == "python-web-v1"  # G-STACK froze the stack used
    assert (store.path / "docs" / "stack-and-skills.md").exists()
    for path in ("docs/urs.md", "docs/requirements.md", "docs/architecture/overview.md", "docs/architecture/openapi.yaml", "docs/plan.md",
                 "memory/S2-urs.md", "memory/S3-requirements.md", "memory/S4-architecture.md", "memory/S5-plan.md"):
        assert (store.path / path).exists(), path
    # each artifact is bound to the approved one before it
    assert store.read_artifact("requirements_approved")["urs_sha256"] == store.artifact_hash("urs_approved")
    assert store.read_artifact("architecture_approved")["requirements_sha256"] == store.artifact_hash("requirements_approved")
    assert store.read_artifact("plan_meta")["architecture_sha256"] == store.artifact_hash("architecture_approved")
    approvals = sorted(p.name for p in (store.path / "approvals").glob("*-decision-*.json"))
    assert approvals == ["G-ARCH-decision-r1.json", "G-ARCH-decision-r2.json", "G-PLAN-decision-r1.json",
                         "G-REQ-decision-r1.json", "G-STACK-decision-r1.json", "G-URS-decision-r1.json"]

    # the approved build plan runs in the scheduler as the build phase
    build = build_plan(store)
    assert build.budget_usd == 12 and {s.gate for s in build.stages} == {"G-UX", "G-BE", "G-MW", "G-UI", "G-TESTS"}
    started = []

    async def build_executor(ctx):
        started.append(ctx.task.id)
        return TaskOutcome(cost_usd=0.1)

    build_result = await Scheduler(build, build_executor, ScriptedGates(), max_parallel=4).run()
    assert build_result.status == "completed" and build_result.max_concurrency >= 3
    assert started.index("be-comp-01") < started.index("mw-comp-02") and started.index("ux-comp-03") < started.index("ui-comp-03")
    events = [json.loads(line)["event"] for line in (store.path / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events.count("gate_decided") == 6


def test_design_plan_is_sequential_with_five_gates():
    plan = design_plan("r", "enhancement", "feature/x", 5)
    assert [(s.name, s.gate) for s in plan.stages] == [("S2", "G-URS"), ("S3", "G-REQ"), ("S3b", "G-STACK"), ("S4", "G-ARCH"), ("S5", "G-PLAN")]
    assert [t.depends_on for t in plan.tasks] == [(), ("urs",), ("requirements",), ("stack",), ("architecture",)]
