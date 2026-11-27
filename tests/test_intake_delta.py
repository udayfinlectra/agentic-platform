"""S1 Intake + G-INTAKE, and W2 enhancement deltas (architecture compared with project memory; only affected components built)."""

import copy
import json

from governance.git_naming import GitRules
from platform_core.gates import GateDecision, ScriptedGates
from platform_core.pipeline import run_design_phase
from platform_core.runstore import RunStore
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.delta import architecture_delta, delta_summary, strip_refs
from platform_core.stages.intake import (
    IntakeStage,
    check_intake,
    context_text,
    finalize_on_approval,
    inspect_repo,
    overlapping,
)
from platform_core.stages.plan import derive_skeleton
from platform_core.workspace import Workspace
from tests import test_architecture_stage as A
from tests import test_design_phase as D
from tests import test_requirements_stage as R
from tests import test_urs_stage as U

RULES = GitRules.load()


def existing_repo(tmp_path, memory_arch=None):
    ws = Workspace(tmp_path / "leave-app", tmp_path / "wt", "feature/initial-setup", RULES)
    ws.init_new("Leave app")
    (ws.repo / "backend" / "app" / "leave").mkdir(parents=True)
    (ws.repo / "backend" / "app" / "leave" / "routes.py").write_text(
        "from fastapi import APIRouter\nrouter = APIRouter()\n\n@router.get('/api/leave-requests')\ndef list_requests():\n    return []\n",
        encoding="utf-8")
    if memory_arch:
        (ws.repo / ".agentic" / "memory" / "architecture.json").write_text(json.dumps(memory_arch), encoding="utf-8")
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "feat: leave app")
    ws.git("checkout", "-q", "development")
    ws.git("merge", "-q", "feature/initial-setup")
    ws.git("branch", "feature/leave-email-reminders")
    return ws


def classification(**over):
    return {"work_type": "enhancement", "name": "leave approval email", "summary": "Email the manager when a request is submitted.",
            "scope_in": ["email on submit"], "scope_out": ["SMS"], "affected_modules": ["backend/app/leave"],
            "risks": ["feature/leave-email-reminders may overlap"], "questions": [], **over}


def intake_script(cls_queue):
    queue = list(cls_queue)

    def script(call):
        if "# Skill: work-classification" in call.system:
            return queue.pop(0) if len(queue) > 1 else queue[0]
        if "# Skill: codebase-mapping" in call.system:
            return {"overview": "FastAPI leave app", "modules": [{"path": "backend/app/leave", "purpose": "leave requests",
                                                                  "relevance": "sends the email"}],
                    "conventions": ["routers per module"], "risks": []}
        raise AssertionError(call.system[:60])
    return script


# ---- facts and checks ---------------------------------------------------------------------------


def test_inspect_repo_reads_branches_files_routes_and_memory(tmp_path):
    ws = existing_repo(tmp_path, {"components": []})
    facts = inspect_repo(ws.repo, RULES)
    assert {"main", "development", "feature/initial-setup", "feature/leave-email-reminders"} <= set(facts["branches"])
    assert facts["routes"] == [{"method": "GET", "path": "/api/leave-requests", "file": "backend/app/leave/routes.py"}]
    assert facts["product_files"] == 1 and "architecture.json" in facts["memory"]["files"]
    assert inspect_repo(tmp_path / "missing")["exists"] is False


def test_overlap_scan():
    assert overlapping(["feature/leave-email-reminders", "bug_fix/login", "feature/x--be-a"], "feature/leave-approval-email", RULES) == \
        ["feature/leave-email-reminders"]


def test_intake_checks(tmp_path):
    ws = existing_repo(tmp_path)
    facts = inspect_repo(ws.repo, RULES)
    stage = IntakeStage(GatewayCaller(R.gateway_with(lambda c: None)))
    ok = stage.assemble(classification(), None, facts)
    assert ok["topic_branch"] == "feature/leave-approval-email" and ok["base_branch"] == "development"
    assert all(r.ok for r in check_intake(ok, facts, RULES, ok["topic_branch"]))

    def failed(intake):
        return {r.id for r in check_intake(intake, facts, RULES, intake["topic_branch"]) if not r.ok}

    assert failed(stage.assemble(classification(work_type="new_development"), None, facts)) == {"N01"}
    assert failed(stage.assemble(classification(affected_modules=["backend/app/payroll"]), None, facts)) == {"N04"}
    assert failed(stage.assemble(classification(risks=[]), None, facts)) == {"N05"}
    assert failed(stage.assemble(classification(name="leave email reminders"), None, facts)) >= {"N03"}
    hot = stage.assemble(classification(work_type="hot_fix", name="login 500"), None, facts)
    assert hot["topic_branch"] == "hot_fix/login-500" and hot["base_branch"] == "main" and hot["pr_into"] == "main"


async def test_intake_retries_then_g_intake_can_correct_the_work_type(tmp_path):
    ws = existing_repo(tmp_path)
    store = RunStore.create(tmp_path / "runs", "run-1", need="email", work_type="enhancement", topic_branch="feature/x")
    stage = IntakeStage(GatewayCaller(R.gateway_with(intake_script([classification(affected_modules=["nope/"]), classification()]))))
    intake, attempts, _, calls = await stage.run("Email the manager", inspect_repo(ws.repo, RULES))
    assert attempts == 2 and intake["context"]["overview"] == "FastAPI leave app"
    assert calls[0].startswith("a13-context/codebase-mapping") and "a11-intake/work-classification" in calls[1]
    store.write_artifact("intake", intake)
    finalize_on_approval(store)("S1", GateDecision("approve", "lead", data={"work_type": "bug_fix", "name": "manager email missing"}))
    approved = store.read_artifact("intake_approved")
    assert approved["topic_branch"] == "bug_fix/manager-email-missing" and store.load_state()["work_type"] == "bug_fix"
    assert (store.path / "docs" / "intake.md").exists() and "Existing system: FastAPI leave app" in context_text(approved)


async def test_design_phase_with_intake_feeds_the_urs(tmp_path):
    seen = []
    base = D.full_script()

    def script(call):
        if "# Skill: work-classification" in call.system:
            return classification(work_type="new_development", name="initial setup", affected_modules=[], risks=[])
        seen.append(call.user)
        return base(call)

    store = RunStore.create(tmp_path / "runs", "run-0001", need=U.NEED, work_type="new_development", topic_branch="feature/initial-setup")
    reviewer = ScriptedGates({"G-URS": [GateDecision("approve", "po", data={"answers": {"OQ-001": "Yes", "OQ-002": "7 years"}})]})
    result = await run_design_phase(U.NEED, GatewayCaller(R.gateway_with(script)), reviewer, store, repo=tmp_path / "none", intake=True)
    assert result.status == "completed", result.reason
    assert [r.gate for r in reviewer.requests][:2] == ["G-INTAKE", "G-URS"]
    assert any("Work type: new_development; branch feature/initial-setup." in u for u in seen)  # URS got the intake context


# ---- enhancement delta ------------------------------------------------------------------------------


async def test_delta_classifies_components_and_limits_the_plan():
    arch, _ = await A.designed()
    current = copy.deepcopy(arch)
    new = copy.deepcopy(arch)
    for c in new["components"]:
        c["fr_refs"], c["nfr_refs"] = [], []
    backend = next(c for c in new["components"] if c["kind"] == "backend")
    backend["fr_refs"] = ["FR-001"]  # the change's requirement lands on one backend component
    delta = architecture_delta(current, new)
    assert delta["affected_components"] == [backend["id"]] and not delta["no_change"]
    assert "build only " + backend["id"] in delta_summary(delta)
    skeleton = derive_skeleton(new, set(delta["affected_components"]))
    assert {t["component_id"] for t in skeleton} == {backend["id"]} and {t["stage"] for t in skeleton} == {"S7", "S10"}

    new["components"].append({**backend, "id": "COMP-99", "name": "Notifications", "module_path": "backend/app/notify/", "fr_refs": []})
    new["endpoints"].append({**new["endpoints"][0], "id": "EP-099", "path": "/api/notify", "component_id": "COMP-99"})
    delta = architecture_delta(current, new)
    assert delta["components"]["added"] == ["COMP-99"]
    assert delta["endpoints"]["added"] == [f"{new['endpoints'][0]['method']} /api/notify"]
    assert "COMP-99" in delta["affected_components"]
    assert architecture_delta(None, new)["baseline"] is False


async def test_strip_refs_hides_earlier_requirement_ids():
    arch, _ = await A.designed()
    shown = strip_refs(arch)
    text = json.dumps(shown)
    assert "fr_refs" not in text and "nfr_refs" not in text and len(shown["components"]) == len(arch["components"])
