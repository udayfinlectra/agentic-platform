"""Plan and build under repository layouts: the task file scopes, the P checks and the build context follow the
architecture's layout (python-web-v1 unchanged; modular-monorepo for AIMosaic-style repositories)."""

import copy

import pytest

from governance import layout as L
from governance.code_checks import check_test_folders
from governance.git_naming import GitRules
from governance.urs_checks import failures
from platform_core.gates import ScriptedGates
from platform_core.runstore import RunStore
from platform_core.scheduler import RunPlan, Scheduler
from platform_core.stages import plan as P
from platform_core.stages.base import StageFailed
from platform_core.stages.build import BuildStage, build_executor, integrate_on_approval, layout_context
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.plan import PlanStage, check_plan, derive_skeleton
from platform_core.workspace import Workspace
from tests import test_architecture_stage as A
from tests import test_build_stages as B
from tests import test_requirements_stage as R

MM = L.load_profile("modular-monorepo")
SOLUTION_MM = {
    **copy.deepcopy(A.SOLUTION),
    "components": [
        {"id": "COMP-01", "name": "Gateway", "kind": "backend", "responsibility": "Leave requests and decisions",
         "module_path": "modules/gateway/src/gateway/", "fr_refs": ["FR-001", "FR-002", "FR-003"], "nfr_refs": ["NFR-001"],
         "depends_on": ["COMP-02"]},
        {"id": "COMP-02", "name": "API middleware", "kind": "middleware", "responsibility": "Sessions and roles",
         "module_path": "apps/api/src/api/middleware/", "fr_refs": [], "nfr_refs": [], "depends_on": []},
        {"id": "COMP-03", "name": "Console", "kind": "frontend", "responsibility": "Request and decide screens",
         "module_path": "apps/web/features/console/src/", "fr_refs": ["FR-001", "FR-002", "FR-003"], "nfr_refs": [],
         "depends_on": ["COMP-01"]},
    ],
    "app_entry": {"module": "api.main", "object": "app", "component_id": "COMP-01"},
}
SHELL = ["apps/api/src/api/__init__.py", "apps/api/src/api/main.py", "apps/api/src/api/health.py", "apps/api/src/api/routers/**"]
EXPECTED_MM = {
    "be-comp-01": ["modules/gateway/src/gateway/**", "db/migrations/gateway/**", *SHELL],
    "mw-comp-02": ["apps/api/src/api/middleware/**"],
    "ux-comp-03": ["apps/web/features/console/docs/ux/**"],
    "ui-comp-03": ["apps/web/features/console/src/**"],
    "test-comp-01": ["modules/gateway/tests/**"],
    "test-comp-02": ["apps/api/tests/unit/middleware/**"],
    "test-comp-03": ["apps/web/features/console/tests/**"],
}


async def designed_mm():
    script, _ = A.scripted({"solution-architecture": [SOLUTION_MM]})
    arch, *_ = await A.stage_with(script, layout=MM).run(A.URS, A.REQ)
    return arch


def refinement_for(skeleton):
    return {"tasks": [{"task_id": t["id"], "description": "", "budget_usd": 0.5, "skills": t["allowed_skills"]} for t in skeleton],
            "risks": [], "assumptions": []}


def assemble(skeleton):
    return PlanStage(GatewayCaller(R.gateway_with(lambda c: None))).assemble("run-1", "new_development", "feature/initial-setup",
                                                                             10.0, skeleton, refinement_for(skeleton))


# ---- plan --------------------------------------------------------------------------------------

async def test_python_web_v1_scopes_are_unchanged():
    arch, _ = await A.designed()
    assert arch["layout"]["name"] == "python-web-v1"
    scopes = {t["id"]: t["file_scope"] for t in derive_skeleton(arch)}
    assert scopes == {"be-comp-01": ["backend/app/leave/**"], "mw-comp-02": ["backend/app/middleware/auth/**"],
                      "ux-comp-03": ["docs/ux/leave-screens/**"], "ui-comp-03": ["frontend/leave/**"],
                      "test-comp-01": ["tests/leave-service/**"], "test-comp-02": ["tests/auth-middleware/**"],
                      "test-comp-03": ["tests/leave-screens/**"]}
    legacy = {k: v for k, v in arch.items() if k != "layout"}  # architectures from before layouts: the default
    assert {t["id"]: t["file_scope"] for t in derive_skeleton(legacy)} == scopes


async def test_modular_monorepo_scopes_follow_the_layout_and_pass_the_plan_checks():
    arch = await designed_mm()
    assert arch["layout"]["name"] == "modular-monorepo"
    skeleton = derive_skeleton(arch)
    assert {t["id"]: t["file_scope"] for t in skeleton} == EXPECTED_MM
    assert {t["id"]: t["depends_on"] for t in skeleton}["mw-comp-02"] == ["be-comp-01"]
    results = check_plan(arch, A.REQ, assemble(skeleton), skeleton, refinement_for(skeleton))
    assert all(r.ok for r in results), failures(results)


async def test_the_app_shell_goes_to_the_entry_owner_only():
    arch = await designed_mm()
    second = {**arch["components"][0], "id": "COMP-04", "name": "Billing", "module_path": "modules/billing/src/billing/", "fr_refs": []}
    arch = {**arch, "components": [*arch["components"], second]}
    scopes = {t["id"]: t["file_scope"] for t in derive_skeleton(arch)}
    assert scopes["be-comp-04"] == ["modules/billing/src/billing/**", "db/migrations/billing/**"]
    assert scopes["be-comp-01"] == EXPECTED_MM["be-comp-01"]
    assert scopes["test-comp-04"] == ["modules/billing/tests/**"]
    assert {t["id"] for t in derive_skeleton(arch, {"COMP-04"})} == {"be-comp-04", "test-comp-04"}


@pytest.mark.parametrize("task,scope", [
    ("test-comp-01", ["tests/gateway/**"]),                 # python-web-v1's tests folder, not the module's
    ("ux-comp-03", ["docs/ux/console/**"]),                 # python-web-v1's UX folder
    ("be-comp-01", ["modules/gateway/src/gateway/**", "apps/api/src/api/middleware/x.py"]),
])
async def test_p07_checks_every_stage_against_the_layout(task, scope):
    arch = await designed_mm()
    skeleton = derive_skeleton(arch)
    plan = assemble(skeleton)
    next(t for t in plan["tasks"] if t["id"] == task)["file_scope"] = scope
    msgs = failures(check_plan(arch, A.REQ, plan, skeleton, refinement_for(skeleton)))
    assert any(m.startswith("P07") and task in m and "modular-monorepo" in m for m in msgs), msgs


async def test_a_layout_without_a_tests_folder_stops_the_plan():
    arch = await designed_mm()
    layout = copy.deepcopy(arch["layout"])
    del layout["components"]["middleware"][0]["tests"]
    arch = {**arch, "layout": layout}
    with pytest.raises(P.LayoutGap, match="no tests folder"):
        derive_skeleton(arch)
    with pytest.raises(StageFailed, match="no tests folder"):
        await PlanStage(GatewayCaller(R.gateway_with(lambda c: None))).run(arch, A.REQ, run_id="r", work_type="new_development",
                                                                            topic="feature/x", budget=10.0)


@pytest.mark.parametrize("glob,root", [
    ("backend/app/leave/**", "backend/app/leave/"), ("apps/api/src/api/main.py", "apps/api/src/api/main.py/"),
    ("apps/api/src/api/*.py", "apps/api/src/api/"), ("**", ""),
])
def test_scope_roots(glob, root):
    assert P._scope_root(glob) == root


# ---- build context -------------------------------------------------------------------------------

async def mm_store(tmp_path):
    arch = await designed_mm()
    store = RunStore.create(tmp_path / "runs", "run-1", work_type="new_development", topic_branch="feature/initial-setup")
    store.write_artifact("architecture_approved", arch)
    store.write_artifact("requirements_approved", R.assembled())
    return arch, store


async def test_build_context_carries_the_layout_block_and_the_app_entry(tmp_path):
    arch, store = await mm_store(tmp_path)
    plan = RunPlan.from_dict(assemble(derive_skeleton(arch)))
    ws = Workspace(tmp_path / "repo", tmp_path / "wt", "feature/initial-setup", GitRules.load())
    stage = BuildStage(GatewayCaller(R.gateway_with(lambda c: None)), store, ws)
    tasks = {t.id: t for t in plan.tasks}
    be = stage.context(tasks["be-comp-01"])
    assert be["layout"] == {
        "name": "modular-monorepo", "code": "modules/gateway/src/gateway/", "import_root": "modules/gateway/src/", "package": "gateway",
        "tests": "modules/gateway/tests/", "ux": None, "migrations": "db/migrations/gateway/", "contract_tests": "tests/contract/gateway/",
        "docs": "modules/gateway/docs/", "files": MM["components"]["backend"][0]["files"], "test_folders": ["unit", "boundary"]}
    entry = be["app_entry"]
    assert entry["you_write_it"] and entry["file"] == "apps/api/src/api/main.py" and entry["target"] == "api.main:app"
    assert entry["routers"] == [{"file": "modules/gateway/src/gateway/api/router.py", "module": "gateway.api.router"}]
    assert entry["middleware"] == [{"path": "apps/api/src/api/middleware/", "module": "api.middleware"}]
    assert entry["shell"] == SHELL and be["file_scope"] == EXPECTED_MM["be-comp-01"]
    assert not stage.context(tasks["test-comp-01"])["app_entry"]["you_write_it"]
    mw = stage.context(tasks["test-comp-02"])["layout"]
    assert mw["package"] == "api.middleware" and mw["tests"] == "apps/api/tests/unit/middleware/" and mw["test_folders"] == []
    ui = stage.context(tasks["ux-comp-03"])["layout"]
    assert ui["ux"] == "apps/web/features/console/docs/ux/" and ui["import_root"] is None and ui["package"] is None


async def test_python_web_v1_build_context_layout():
    arch, _ = await A.designed()
    block = layout_context(L.of(arch), arch["components"][0])
    assert block == {"name": "python-web-v1", "code": "backend/app/leave/", "import_root": "", "package": "backend.app.leave",
                     "tests": "tests/leave-service/", "ux": None, "migrations": "backend/app/leave/migrations/",
                     "contract_tests": "tests/leave-service-contract/", "docs": None,
                     "files": {"router": "router.py", "schemas": "schemas.py", "service": "service.py", "models": "models.py"},
                     "test_folders": []}


def test_k11_test_folders():
    def bundle(*paths):
        return {"files": [{"path": p, "content": "def test_x():\n    pass\n", "purpose": ""} for p in paths]}

    tests = "modules/gateway/tests/"
    assert check_test_folders(bundle(f"{tests}unit/test_a.py", f"{tests}boundary/x/test_b.py", f"{tests}conftest.py",
                                     f"{tests}fixtures/data.py"), tests, ["unit", "boundary"]).ok
    result = check_test_folders(bundle(f"{tests}test_a.py", f"{tests}integration/test_b.py"), tests, ["unit", "boundary"])
    assert not result.ok and len(result.problems) == 2 and "modules/gateway/tests/unit/" in result.problems[0]


# ---- a full build phase on the modular-monorepo layout (real git) ------------------------------------

def mm_overrides():
    """Skill outputs that write where task_context.layout says; the gateway's first test bundle misses the test folders."""
    attempts = {"tests": 0}

    def bundle(files):
        return {"files": [{"path": p, "content": c, "purpose": "test"} for p, c in files], "notes": []}

    def backend(ctx):
        lay, own = ctx["layout"], [e for e in ctx["all_endpoints"] if e["component_id"] == ctx["component"]["id"]]
        routes = "".join(f"\n@router.{e['method'].lower()}(\"{e['path']}\")\nasync def ep_{i}():\n    return {{}}\n" for i, e in enumerate(own))
        files = [(lay["code"] + lay["files"]["router"], "from fastapi import APIRouter\n\nrouter = APIRouter()\n" + routes),
                 (lay["code"] + "api/__init__.py", '"""The module API."""\n')]
        entry = ctx["app_entry"]
        if entry["you_write_it"]:
            imports = "".join(f"from {r['module']} import router as r{i}\n" for i, r in enumerate(entry["routers"]))
            files += [(entry["file"], f"from fastapi import FastAPI\n\n{imports}\napp = FastAPI()\napp.include_router(r0)\n"),
                      ("apps/api/src/api/__init__.py", '"""The API app."""\n'),
                      ("apps/api/src/api/health.py", "def health():\n    return {'ok': True}\n")]
        return bundle(files)

    def migrations(ctx):
        return bundle([(ctx["layout"]["migrations"] + "0001_init.py", "def upgrade():\n    pass\n\n\ndef downgrade():\n    pass\n")])

    def tests(ctx):
        lay = ctx["layout"]
        folder = lay["tests"] + (lay["test_folders"][0] + "/" if lay["test_folders"] else "")
        if ctx["component"]["id"] == "COMP-01" and attempts["tests"] == 0:
            attempts["tests"] += 1
            folder = lay["tests"]  # first try: outside unit/ and boundary/ -> K11
        body = "".join(f"\ndef test_{a['id'].lower().replace('-', '_')}_case():\n    assert True\n" for a in ctx["acceptance_criteria"])
        body += "".join(f"\ndef test_{t['test_id'].lower().replace('-', '_')}_mitigated():\n    assert True\n" for t in ctx["threats"])
        return bundle([(folder + "test_component.py", body or "\ndef test_placeholder():\n    assert True\n")])

    many = 10
    return {"fastapi-backend": [backend] * many, "db-migrations": [migrations] * many, "test-authoring": [tests] * many}


async def test_modular_monorepo_build_phase_writes_into_the_layout(tmp_path):
    arch, store = await mm_store(tmp_path)
    ws = Workspace(tmp_path / "repo", tmp_path / "wt", "feature/initial-setup", GitRules.load())
    ws.init_new("Console")
    plan = RunPlan.from_dict(assemble(derive_skeleton(arch)))
    script, log = B.make_script(mm_overrides())
    stage = BuildStage(GatewayCaller(R.gateway_with(script)), store, ws)
    result = await Scheduler(plan, build_executor(stage), ScriptedGates(), store=store, max_parallel=4,
                             on_stage_approved=integrate_on_approval(store, ws, plan)).run()
    assert result.status == "completed", result.reason
    files = set(ws.files_on_topic())
    for path in ("modules/gateway/src/gateway/api/router.py", "modules/gateway/src/gateway/models.py", "db/migrations/gateway/0001_init.py",
                 "apps/api/src/api/main.py", "apps/api/src/api/health.py", "apps/api/src/api/middleware/auth.py",
                 "apps/web/features/console/src/index.html", "apps/web/features/console/docs/ux/spec.md",
                 "apps/web/features/console/docs/ux/scr-01.md", "modules/gateway/tests/unit/test_component.py",
                 "apps/api/tests/unit/middleware/test_component.py", "apps/web/features/console/tests/unit/test_component.py"):
        assert path in files, path
    assert not any(p.startswith(("backend/", "frontend/", "docs/ux/", "tests/")) for p in files)
    retried = [u for s, c, u in log if s == "test-authoring" and c == "COMP-01"]
    assert len(retried) == 2 and "K11 test folders" in retried[1] and "modules/gateway/tests/test_component.py" in retried[1]
    assert store.read_artifact("build-test-comp-01")["attempts"] == 2


def test_a_worker_component_gets_build_and_test_tasks_and_middleware_counts_for_coverage():
    """A run failed S5 with P05/P09: FRs and a threat on a worker had no tasks, and an FR only on middleware had no build task."""
    from platform_core.stages.plan import derive_skeleton, stage_scopes

    arch = {"components": [
        {"id": "COMP-01", "name": "Core", "kind": "backend", "module_path": "backend/app/core/", "fr_refs": ["FR-001"]},
        {"id": "COMP-02", "name": "Auth", "kind": "middleware", "module_path": "backend/app/middleware/auth/", "fr_refs": ["FR-013"]},
        {"id": "COMP-04", "name": "Jobs", "kind": "worker", "module_path": "backend/app/worker/", "fr_refs": ["FR-015"]}],
        "app_entry": {"module": "backend.app.core.main", "object": "app", "component_id": "COMP-01"}}
    assert stage_scopes(arch, arch["components"][2]) == {"S7": ["backend/app/worker/**"], "S10": ["tests/jobs/**"]}
    tasks = {t["id"]: t for t in derive_skeleton(arch)}
    assert tasks["wk-comp-04"]["stage"] == "S7" and tasks["wk-comp-04"]["agent_id"] == "a05-backend"
    assert tasks["test-comp-04"]["file_scope"] == ["tests/jobs/**"]
    assert "mw-comp-02" in tasks
