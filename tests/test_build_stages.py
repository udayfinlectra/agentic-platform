"""Build stages S6–S10 with real git: code checks, workspace/Integrator, and a full build-phase run."""

import json

import pytest

from governance.code_checks import check_ac_coverage, check_bundle, check_routes, check_ui_calls, check_ux
from governance.git_naming import GitRules
from governance.urs_checks import failures
from platform_core.gates import GateDecision, RecordingGates, ScriptedGates
from platform_core.runstore import RunStore
from platform_core.scheduler import RunPlan, Scheduler
from platform_core.stages.build import BuildStage, build_executor, integrate_on_approval
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.plan import PlanStage, derive_skeleton
from platform_core.workspace import MergeConflict, Workspace
from tests import test_architecture_stage as A
from tests import test_requirements_stage as R

RULES = GitRules.load()


def ctx_of(user: str) -> dict:
    return json.loads(user.split("<task_context>\n")[1].split("\n</task_context>")[0])


def make_script(overrides=None):
    """Writes plausible files for every build skill, derived from the task context. overrides: skill -> list of fns(ctx)->bundle."""
    overrides = {k: list(v) for k, v in (overrides or {}).items()}
    log = []

    def bundle(files, notes=()):
        return {"files": [{"path": p, "content": c, "purpose": "test"} for p, c in files], "notes": list(notes)}

    def default(skill, ctx):
        comp, scope = ctx["component"], ctx["file_scope"][0].removesuffix("**")
        own = [e for e in ctx["all_endpoints"] if e["component_id"] == comp["id"]]
        if skill == "ux-spec":
            eps = [e["id"] for e in ctx["endpoints"]] or [ctx["all_endpoints"][0]["id"]]
            return {"screens": [{"id": "SCR-01", "name": "Requests", "purpose": "Submit and decide", "actor_ids": ["ACT-1"],
                                 "fr_refs": comp["fr_refs"], "elements": ["list", "form"],
                                 "actions": [{"label": "Submit", "endpoint_id": eps[0], "result": "request listed"}]}], "notes": []}
        if skill == "wireframing":
            return bundle([(f"{scope}scr-01.md", "# SCR-01\n```\n[ list ]\n```\n")])
        if skill == "sqlalchemy-models":
            return bundle([(f"{scope}models.py", "from sqlalchemy.orm import DeclarativeBase\n\nclass Base(DeclarativeBase):\n    pass\n")])
        if skill == "fastapi-backend":
            routes = "".join(f"\n@router.{e['method'].lower()}(\"{e['path']}\")\nasync def ep_{i}():\n    return {{}}\n" for i, e in enumerate(own))
            files = [(f"{scope}router.py", "from fastapi import APIRouter\n\nrouter = APIRouter()\n" + routes)]
            if ctx["app_entry"]["you_write_it"]:  # the component that owns the architecture's app_entry writes it
                files.append((ctx["app_entry"]["file"], "from fastapi import FastAPI\n\napp = FastAPI()\n"))
            return bundle(files)
        if skill == "db-migrations":
            return bundle([(f"{scope}migrations/0001_init.py", "def upgrade():\n    pass\n\n\ndef downgrade():\n    pass\n")])
        if skill == "middleware-security":
            return bundle([(f"{scope}auth.py", "import os\n\nSECRET = os.environ['SESSION_SECRET']\n\n\ndef require_user():\n    return None\n")])
        if skill == "error-handling":
            return bundle([(f"{scope}errors.py", "def handler(exc):\n    return {'error': 'x', 'message': str(exc)}\n")])
        if skill == "frontend-ui":
            return bundle([(f"{scope}index.html", "<!doctype html><title>Leave</title><label>Start<input id=s></label>\n")])
        if skill == "api-client":
            calls = "".join(f"export const f{i} = (id) => fetch(`{e['path'].replace('{id}', '${id}')}`, {{method: '{e['method']}'}});\n"
                            for i, e in enumerate(ctx["all_endpoints"]))
            return bundle([(f"{scope}api.js", calls)])
        if skill == "test-authoring":
            tests = "".join(f"\ndef test_{a['id'].lower().replace('-', '_')}_case():\n    assert True\n" for a in ctx["acceptance_criteria"])
            tests += "".join(f"\ndef test_{t['test_id'].lower().replace('-', '_')}_mitigated():\n    assert True\n" for t in ctx["threats"])
            return bundle([(f"{scope}test_component.py", tests or "\ndef test_placeholder():\n    assert True\n")])
        raise AssertionError(skill)

    def script(call):
        skill = call.system.split("# Skill: ")[1].split("\n")[0].strip()
        ctx = ctx_of(call.user)
        log.append((skill, ctx["component"]["id"], call.user))
        queue = overrides.get(skill)
        return queue.pop(0)(ctx) if queue else default(skill, ctx)

    return script, log


async def build_setup(tmp_path, overrides=None):
    arch, _ = await A.designed()
    req = R.assembled()
    store = RunStore.create(tmp_path / "runs", "run-1", work_type="new_development", topic_branch="feature/initial-setup")
    store.write_artifact("architecture_approved", arch)
    store.write_artifact("requirements_approved", req)
    ws = Workspace(tmp_path / "repo", tmp_path / "worktrees", "feature/initial-setup", RULES)
    ws.init_new("Leave requests")
    skeleton = derive_skeleton(arch)
    refinement = {"tasks": [{"task_id": t["id"], "description": "", "budget_usd": 0.5, "skills": t["allowed_skills"]} for t in skeleton],
                  "risks": [], "assumptions": []}
    plan_dict = PlanStage(GatewayCaller(R.gateway_with(lambda c: None))).assemble("run-1", "new_development", "feature/initial-setup",
                                                                                   10.0, skeleton, refinement)
    plan = RunPlan.from_dict(plan_dict)
    script, log = make_script(overrides)
    stage = BuildStage(GatewayCaller(R.gateway_with(script)), store, ws)
    return store, ws, plan, stage, log


# ---- code checks ----------------------------------------------------------------------------

def bundle_of(*files):
    return {"files": [{"path": p, "content": c, "purpose": ""} for p, c in files], "notes": []}


@pytest.mark.parametrize("files,check", [
    ((("backend/app/other/x.py", "x = 1\n"),), "K02"),
    ((("../escape.py", "x = 1\n"),), "K02"),
    ((("backend/app/leave/x.py", "x = 1\n"), ("backend/app/leave/x.py", "y = 2\n")), "K03"),
    ((("backend/app/leave/x.py", "def broken(:\n"),), "K04"),
    ((("backend/app/leave/x.py", "API_KEY = 'sk-ant-api03-abcdefghijklmnop'\n"),), "K05"),
    ((("backend/app/leave/x.py", "password = \"hunter2hunter2\"\n"),), "K05"),
    ((("backend/app/leave/x.py", "   \n"),), "K06"),
])
def test_bundle_checks(files, check):
    assert any(f.startswith(check) for f in failures(check_bundle(bundle_of(*files), ["backend/app/leave/**"])))


def test_route_ui_ac_and_ux_checks():
    eps = [{"id": "EP-001", "method": "POST", "path": "/api/leave-requests", "component_id": "C"},
           {"id": "EP-002", "method": "POST", "path": "/api/leave-requests/{id}/approve", "component_id": "C"}]
    assert not check_routes(bundle_of(("r.py", '@router.post("/api/leave-requests")\n')), eps).ok
    assert check_routes(bundle_of(("r.py", '@router.post("/api/leave-requests")\n@router.post("/api/leave-requests/{id}/approve")\n')), eps).ok
    assert check_ui_calls(bundle_of(("api.js", "fetch(`/api/leave-requests/${id}/approve`)")), eps).ok
    assert not check_ui_calls(bundle_of(("api.js", "fetch('/api/payroll')")), eps).ok
    assert not check_ac_coverage(bundle_of(("t.py", "def test_ac_001_x(): pass\n")), ["AC-001", "AC-002"]).ok
    spec = {"screens": [{"id": "SCR-01", "fr_refs": ["FR-001"], "actions": [{"label": "x", "endpoint_id": "EP-009"}]}]}
    result = check_ux(spec, ["FR-001", "FR-002"], {"EP-001"})
    assert not result.ok and len(result.problems) == 2


# ---- workspace and Integrator (real git) ------------------------------------------------------

def test_repo_setup_task_branches_and_integration(tmp_path):
    ws = Workspace(tmp_path / "repo", tmp_path / "wt", "feature/initial-setup", RULES)
    ws.init_new("Demo")
    assert {"main", "development", "feature/initial-setup"} <= ws.branches()
    a, b = ws.task_worktree("be-comp-01"), ws.task_worktree("ui-comp-03")
    assert a.branch == "feature/initial-setup--be-comp-01"
    ws.commit_files(a, [{"path": "backend/app/x.py", "content": "x = 1\n"}], "feat(backend): x", "run-1")
    ws.commit_files(b, [{"path": "frontend/index.html", "content": "<p>hi</p>\n"}], "feat(ui): y", "run-1")
    assert ws.integrate([a.branch, b.branch]) == [a.branch, b.branch]
    assert {"backend/app/x.py", "frontend/index.html", ".agentic/memory/project.md"} <= set(ws.files_on_topic())
    assert "backend/app/x.py" not in ws.git("ls-tree", "-r", "--name-only", "main")
    assert "Run-Id: run-1" in ws.git("log", "-1", "--format=%B", a.branch)


def test_conflicting_branches_raise_e5(tmp_path):
    ws = Workspace(tmp_path / "repo", tmp_path / "wt", "feature/initial-setup", RULES)
    ws.init_new("Demo")
    a, b = ws.task_worktree("a"), ws.task_worktree("b")
    ws.commit_files(a, [{"path": "shared.py", "content": "x = 1\n"}], "a", "r")
    ws.commit_files(b, [{"path": "shared.py", "content": "x = 2\n"}], "b", "r")
    ws.integrate([a.branch])
    with pytest.raises(MergeConflict, match="E5"):
        ws.integrate([b.branch])
    assert ws.git("status", "--porcelain") == ""  # merge aborted cleanly


# ---- full build phase -------------------------------------------------------------------------

async def test_build_phase_writes_code_on_task_branches_and_integrates(tmp_path):
    store, ws, plan, stage, log = await build_setup(tmp_path)
    gates = RecordingGates(ScriptedGates(), store)
    result = await Scheduler(plan, build_executor(stage), gates, store=store, max_parallel=4,
                             on_stage_approved=integrate_on_approval(store, ws, plan)).run()
    assert result.status == "completed", result.reason
    files = set(ws.files_on_topic())
    for path in ("backend/app/leave/router.py", "backend/app/leave/models.py", "backend/app/leave/migrations/0001_init.py",
                 "backend/app/middleware/auth/auth.py", "frontend/leave/api.js", "frontend/leave/index.html",
                 "docs/ux/leave-screens/spec.md", "docs/ux/leave-screens/scr-01.md",
                 "tests/leave-service/test_component.py", "tests/leave-screens/test_component.py"):
        assert path in files, path
    assert {f"integration-s{n}" for n in (6, 7, 8, 9, 10)} <= {p.stem for p in (store.path / "artifacts").glob("integration-*.json")}
    # the UI saw the approved UX spec; backend skills ran models first, then routes and migrations together
    ui_call = next(u for s, c, u in log if s == "frontend-ui")
    assert ctx_of(ui_call)["ux_spec"]["screens"][0]["id"] == "SCR-01"
    be = [s for s, c, _ in log if c == "COMP-01" and s in ("sqlalchemy-models", "fastapi-backend", "db-migrations")]
    assert be[0] == "sqlalchemy-models" and set(be[1:]) == {"fastapi-backend", "db-migrations"}
    assert "files_from_sqlalchemy-models" in next(u for s, c, u in log if s == "fastapi-backend")
    # each task committed on its own branch; nothing reached main or development
    assert all(b.startswith("feature/initial-setup--") for b in ws.branches() - {"main", "development", "feature/initial-setup"})
    assert ws.files_on_topic() != sorted(ws.git("ls-tree", "-r", "--name-only", "development").splitlines())


async def test_missing_route_and_out_of_scope_files_are_sent_back(tmp_path):
    def missing_route(ctx):
        return {"files": [{"path": f"{ctx['file_scope'][0].removesuffix('**')}router.py", "content": "router = None\n", "purpose": ""}],
                "notes": []}

    def out_of_scope(ctx):
        return {"files": [{"path": "frontend/leave/hack.js", "content": "x\n", "purpose": ""}], "notes": []}

    store, ws, plan, stage, log = await build_setup(tmp_path, {"fastapi-backend": [missing_route], "error-handling": [out_of_scope]})
    result = await Scheduler(plan, build_executor(stage), ScriptedGates(), store=store, max_parallel=4,
                             on_stage_approved=integrate_on_approval(store, ws, plan)).run()
    assert result.status == "completed", result.reason
    retried_be = [u for s, c, u in log if s == "sqlalchemy-models"][1]
    assert "K07 routes" in retried_be and "not implemented" in retried_be
    retried_mw = [u for s, c, u in log if s == "middleware-security"][1]
    assert "K02 file scope" in retried_mw and "frontend/leave/hack.js" in retried_mw
    assert store.read_artifact("build-be-comp-01")["attempts"] == 2


async def test_rework_at_a_build_gate_reruns_that_stage_only(tmp_path):
    store, ws, plan, stage, log = await build_setup(tmp_path)
    gates = ScriptedGates({"G-UI": [GateDecision("request_changes", comment="Add an empty state"), GateDecision("approve")]})
    result = await Scheduler(plan, build_executor(stage), gates, store=store, max_parallel=4,
                             on_stage_approved=integrate_on_approval(store, ws, plan)).run()
    assert result.status == "completed"
    ui_runs = [u for s, c, u in log if s == "frontend-ui"]
    assert len(ui_runs) == 2 and "Add an empty state" in ui_runs[1]
    assert len([1 for s, c, _ in log if s == "sqlalchemy-models"]) == 1


async def test_a_later_skill_may_replace_a_file_of_the_lead_skill(tmp_path):
    """A run failed K03 ("written more than once") because a later skill returned a file the lead skill had written."""
    def migrations_also_return_models(ctx):
        scope = ctx["file_scope"][0].removesuffix("**")
        return {"files": [{"path": f"{scope}migrations/0001_init.py", "content": "def upgrade():\n    pass\n", "purpose": ""},
                          {"path": f"{scope}models.py", "content": "# replaced by the later skill\nBase = object\n", "purpose": ""}],
                "notes": []}

    store, ws, plan, stage, _ = await build_setup(tmp_path, {"db-migrations": [migrations_also_return_models]})
    result = await Scheduler(plan, build_executor(stage), ScriptedGates(), store=store, max_parallel=4,
                             on_stage_approved=integrate_on_approval(store, ws, plan)).run()
    assert result.status == "completed", result.reason
    assert store.read_artifact("build-be-comp-01")["attempts"] == 1  # accepted at once, not sent back for K03
    assert "replaced by the later skill" in ws.git("show", f"{ws.topic}:backend/app/leave/models.py")
