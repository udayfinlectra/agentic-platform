import copy

import pytest

from governance.urs_checks import failures
from platform_core.gates import GateDecision, RecordingGates, ScriptedGates
from platform_core.runstore import RunStore
from platform_core.scheduler import RunPlan, Scheduler
from platform_core.stages import plan as plan_stage
from platform_core.stages.base import StageFailed
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.plan import PlanStage, check_plan, derive_skeleton, render_markdown
from tests import test_architecture_stage as A
from tests import test_requirements_stage as R

REQ = R.REQ if hasattr(R, "REQ") else R.assembled()


async def approved_arch():
    arch, _ = await A.designed()
    return arch


def refinement_for(skeleton, budget_each=0.5, drop=(), extra_skill=None):
    tasks = [{"task_id": t["id"], "description": f"Build {t['component_id']}", "budget_usd": budget_each,
              "skills": t["allowed_skills"][:1] + ([extra_skill] if extra_skill and t["stage"] == "S7" else [])}
             for t in skeleton if t["id"] not in drop]
    return {"tasks": tasks, "risks": ["Approval rules may change"], "assumptions": ["One manager per employee"]}


def scripted(queue_factories):
    """queue_factories: list of callables skeleton -> refinement, consumed per call."""
    log = []

    def script(call):
        assert "# Skill: task-dag-planning" in call.system
        log.append(call.user)
        skeleton = __import__("json").loads(call.user.split("<task_skeleton>\n")[1].split("\n</task_skeleton>")[0])
        factory = queue_factories.pop(0) if len(queue_factories) > 1 else queue_factories[0]
        return factory(skeleton)

    return script, log


def stage_with(script, **kw):
    return PlanStage(GatewayCaller(R.gateway_with(script)), **kw)


async def test_skeleton_follows_the_blueprint_stage_rules():
    skeleton = derive_skeleton(await approved_arch())
    by_id = {t["id"]: t for t in skeleton}
    assert set(by_id) == {"be-comp-01", "mw-comp-02", "ux-comp-03", "ui-comp-03", "test-comp-01", "test-comp-02", "test-comp-03"}
    assert by_id["mw-comp-02"]["depends_on"] == ["be-comp-01"]  # middleware after backend
    assert by_id["ui-comp-03"]["depends_on"] == ["ux-comp-03"]  # UI after its UX
    assert by_id["be-comp-01"]["file_scope"] == ["backend/app/leave/**"] and by_id["be-comp-01"]["agent_id"] == "a05-backend"
    assert by_id["test-comp-03"]["file_scope"] == ["tests/leave-screens/**"]


async def test_plan_passes_checks_and_is_a_runnable_dag():
    arch = await approved_arch()
    script, log = scripted([lambda sk: refinement_for(sk)])
    plan, meta, attempts, _cost, _calls = await stage_with(script).run(arch, REQ, run_id="run-1", work_type="new_development",
                                                                     topic="feature/initial-setup", budget=10.0)
    assert attempts == 1 and plan["run_id"] == "run-1-build"
    assert [s["name"] for s in plan["stages"]] == ["S6", "S7", "S8", "S9", "S10"]
    assert [s["gate"] for s in plan["stages"]] == ["G-UX", "G-BE", "G-MW", "G-UI", "G-TESTS"]
    assert RunPlan.from_dict(plan).tasks and meta["risks"] and "<run_budget_usd>10.0</run_budget_usd>" in log[0]
    skeleton = derive_skeleton(arch)
    results = check_plan(arch, REQ, plan, skeleton, refinement_for(skeleton))
    assert [r.id for r in results] == [f"P{i:02d}" for i in range(1, 10)] and all(r.ok for r in results)


@pytest.mark.parametrize("make,check", [
    (lambda sk: refinement_for(sk, drop=("ui-comp-03",)), "P02"),
    (lambda sk: {**refinement_for(sk), "tasks": [*refinement_for(sk)["tasks"], {"task_id": "be-extra", "description": "x",
                                                                                "budget_usd": 0.1, "skills": ["fastapi-backend"]}]}, "P02"),
    (lambda sk: refinement_for(sk, extra_skill="frontend-ui"), "P03"),
    (lambda sk: refinement_for(sk, budget_each=5.0), "P04"),
    (lambda sk: refinement_for(sk, budget_each=0.0), "P04"),
])
async def test_planner_output_checks(make, check):
    arch = await approved_arch()
    skeleton = derive_skeleton(arch)
    refinement = make(skeleton)
    plan = PlanStage(GatewayCaller(R.gateway_with(lambda c: None))).assemble("run-1", "new_development", "feature/x", 10.0,
                                                                             skeleton, refinement)
    assert any(f.startswith(check) for f in failures(check_plan(arch, REQ, plan, skeleton, refinement)))


async def test_structural_checks_catch_tampered_plans():
    arch = await approved_arch()
    skeleton = derive_skeleton(arch)
    refinement = refinement_for(skeleton)
    stage = PlanStage(GatewayCaller(R.gateway_with(lambda c: None)))
    plan = stage.assemble("run-1", "new_development", "feature/x", 10.0, skeleton, refinement)
    bad = copy.deepcopy(plan)
    next(t for t in bad["tasks"] if t["id"] == "mw-comp-02")["file_scope"] = ["backend/app/leave/auth/**"]
    msgs = failures(check_plan(arch, REQ, bad, skeleton, refinement))
    assert any(m.startswith("P06") for m in msgs) and any(m.startswith("P07") for m in msgs)
    no_tests = copy.deepcopy(plan)
    no_tests["tasks"] = [t for t in no_tests["tasks"] if t["stage"] != "S10"]
    no_tests["stages"] = [s for s in no_tests["stages"] if s["name"] != "S10"]
    assert any(m.startswith("P05") and "no test task" in m for m in failures(check_plan(arch, REQ, no_tests, skeleton, refinement)))


async def test_over_budget_goes_back_to_the_planner_then_e2():
    arch = await approved_arch()
    script, log = scripted([lambda sk: refinement_for(sk, budget_each=5.0), lambda sk: refinement_for(sk, budget_each=1.0)])
    plan, *_ = await stage_with(script).run(arch, REQ, run_id="r", work_type="new_development", topic="feature/x", budget=10.0)
    assert "P04 budget" in log[1] and sum(t["budget_usd"] for t in plan["tasks"]) == 7.0
    script, _ = scripted([lambda sk: refinement_for(sk, budget_each=5.0)])
    with pytest.raises(StageFailed, match="P04"):
        await stage_with(script).run(arch, REQ, run_id="r", work_type="new_development", topic="feature/x", budget=10.0)


async def test_markdown_and_g_plan_budget_edit(tmp_path):
    arch = await approved_arch()
    store = RunStore.create(tmp_path, "run-1", work_type="new_development", topic_branch="feature/initial-setup")
    store.write_artifact("architecture_approved", arch)
    store.write_artifact("requirements_approved", REQ)
    script, _ = scripted([lambda sk: refinement_for(sk)])
    plan = RunPlan.from_dict({"run_id": "run-1", "work_type": "new_development", "topic_branch": "feature/initial-setup",
                              "budget_usd": 20, "stages": [{"name": "S5", "gate": "G-PLAN"}],
                              "tasks": [{"id": "plan", "stage": "S5", "agent_id": "a00-planner"}]})
    gates = RecordingGates(ScriptedGates({"G-PLAN": [GateDecision("approve", reviewer="tl", data={"budget_usd": 15})]}), store)
    result = await Scheduler(plan, plan_stage.plan_executor(stage_with(script), store, budget=10.0), gates, store=store,
                             on_stage_approved=plan_stage.finalize_on_approval(store)).run()
    assert result.status == "completed"
    approved = store.read_artifact("run_plan_approved")
    assert approved["budget_usd"] == 15 and RunPlan.from_dict(approved)
    md = (store.path / "docs" / "plan.md").read_text(encoding="utf-8")
    assert "subgraph S7" in md and "be_comp_01 --> mw_comp_02" in md and "## Risks" in md
    assert render_markdown(approved, store.read_artifact("plan_meta")).startswith("# Build plan `run-1-build`")
