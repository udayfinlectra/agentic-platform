"""Review fixes for repository layouts: worker components have a place in both profiles, modular-monorepo isolates its
modules (K12) and keeps memory and topic-branch settings, layout paths stay inside the repository, and the generator
scripts write the skill versions that are in skills/*/skill.yaml."""

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from governance import layout as L
from governance.architecture_checks import check_architecture
from governance.code_checks import check_imports
from governance.urs_checks import failures
from platform_core import layout as PL
from platform_core.stages.build import BuildStage
from tests import test_architecture_stage as A

ROOT = Path(__file__).resolve().parents[1]
WEB = L.load_profile("python-web-v1")
MM = L.load_profile("modular-monorepo")


def a05(arch):
    return [p for p in failures(check_architecture(A.REQ, arch, A.ROOTS)) if p.startswith("A05")]


async def with_worker(layout, module_path):
    arch, _ = await A.designed()
    arch["layout"] = layout
    arch["components"].append({"id": "COMP-09", "name": "Reminder jobs", "kind": "worker", "responsibility": "Send reminders",
                               "module_path": module_path, "fr_refs": [], "nfr_refs": [], "depends_on": []})
    return arch


# ---- findings 1/4: worker components ----------------------------------------------------------------

async def test_python_web_v1_worker_under_backend_app_passes_a05():
    arch = await with_worker(WEB, "backend/app/jobs/")
    assert not any(r.id == "A01" and not r.ok for r in check_architecture(A.REQ, arch, A.ROOTS))
    assert a05(arch) == []
    cp = L.component_paths(WEB, {"kind": "worker", "module_path": "backend/app/jobs/", "name": "Reminder jobs"})
    assert (cp["import_root"], cp["package"], cp["tests"]) == ("", "backend.app.jobs", "tests/reminder-jobs/")


async def test_python_web_v1_worker_outside_backend_app_still_fails():
    assert any("does not fit" in p for p in a05(await with_worker(WEB, "workers/jobs/")))


async def test_modular_monorepo_worker_passes_a05():
    arch = await with_worker(MM, "apps/workers/ingest/src/")
    for c in arch["components"]:
        c["module_path"] = {"backend": "modules/leave/src/leave/", "middleware": "apps/api/src/api/middleware/auth/",
                            "frontend": "apps/web/features/leave/src/"}.get(c["kind"], c["module_path"])
    assert a05(arch) == []


def test_modular_monorepo_worker_in_apps_workers():
    cp = L.component_paths(MM, {"kind": "worker", "module_path": "apps/workers/ingest/src/", "name": "Ingest"})
    assert cp["matched"] and cp["tests"] == "apps/workers/ingest/tests/"
    assert L.match(MM, "worker", "modules/ingest/src/ingest/") is None


async def test_workers_are_built_and_tested_like_backend_components():
    from platform_core.stages.plan import derive_skeleton

    arch = await with_worker(WEB, "backend/app/jobs/")
    ids = {t["id"]: t for t in derive_skeleton(arch)}
    assert ids["wk-comp-09"]["stage"] == "S7" and ids["wk-comp-09"]["file_scope"] == ["backend/app/jobs/**"]
    assert "test-comp-09" in ids


def test_python_web_v1_backend_wins_over_worker_for_intake():
    """Intake classifies folders by the first kind that matches: backend/app/x/ is still a backend."""
    assert L.kinds(WEB)[0] == "backend" and L.kinds(WEB)[-1] == "worker"


# ---- shared decision (a): memory and git keys ------------------------------------------------------------

def test_memory_and_git_keys():
    assert MM["memory"] is False and MM["git"] == {"topic": "agent/{run_id}"}
    assert "memory" not in WEB and "git" not in WEB
    assert PL.validate(MM) == [] and PL.validate(WEB) == []
    assert PL.validate({**WEB, "memory": "no"}) and PL.validate({**WEB, "git": {"prefix": "x/"}})


# ---- finding 6: isolated modules (K12) --------------------------------------------------------------------

def mm_arch():
    comps = [
        {"id": "COMP-01", "name": "Gateway", "kind": "backend", "module_path": "modules/gateway/src/gateway/"},
        {"id": "COMP-02", "name": "Chat", "kind": "backend", "module_path": "modules/chat/src/chat/"},
        {"id": "COMP-03", "name": "Payments", "kind": "integration", "module_path": "modules/payments/src/payments/"},
        {"id": "COMP-04", "name": "Middleware", "kind": "middleware", "module_path": "apps/api/src/api/middleware/"},
        {"id": "COMP-05", "name": "Console", "kind": "frontend", "module_path": "apps/web/features/console/src/"},
    ]
    return {"layout": MM, "components": comps}


def test_isolated_packages():
    arch = mm_arch()
    comps = {c["id"]: c for c in arch["components"]}
    assert L.isolated_packages(MM, arch, comps["COMP-02"]) == ["gateway", "payments"]
    assert L.isolated_packages(MM, arch, comps["COMP-03"]) == ["gateway", "chat"]
    assert L.isolated_packages(MM, arch, comps["COMP-04"]) == []
    assert L.isolated_packages(WEB, {**arch, "layout": WEB}, comps["COMP-02"]) == []  # python-web-v1: no isolation
    assert "isolate_modules" not in WEB and MM["isolate_modules"] is True


def bundle(*files):
    return {"files": [{"path": p, "content": c, "purpose": "code"} for p, c in files], "notes": []}


def test_k12_check_imports():
    code = "modules/chat/src/chat/"
    ok = bundle((code + "service.py", "import os\nfrom chat.domain import Room\nfrom . import x\nimport gatewayish\n"),
                ("apps/api/src/api/main.py", "from gateway.api.router import router\n"))  # the app shell may wire modules
    assert check_imports(ok, code, ["gateway", "payments"]).ok
    bad = bundle((code + "service.py", "import gateway\nfrom payments.adapters import Client\n\ndef f():\n    import gateway.domain\n"))
    result = check_imports(bad, code, ["gateway", "payments"])
    assert result.id == "K12" and not result.ok and len(result.problems) == 3
    assert "service.py:1 imports gateway" in result.problems[0]


def stage_with(arch):
    stage = BuildStage.__new__(BuildStage)
    stage._store = SimpleNamespace(read_artifact=lambda name: arch)
    return stage


def ctx_for(arch, cid):
    comp = next(c for c in arch["components"] if c["id"] == cid)
    comp = {**comp, "fr_refs": [], "responsibility": ""}
    return {"component": comp, "file_scope": [comp["module_path"] + "**"], "all_endpoints": [], "requirements": [],
            "app_entry": {"you_write_it": False}}


def test_build_check_wires_k12_for_modular_monorepo_only():
    arch = mm_arch()
    task = SimpleNamespace(stage="S7", id="be-comp-02")
    bad = bundle(("modules/chat/src/chat/service.py", "from gateway.service import send\n"))
    problems = stage_with(arch).check(task, ctx_for(arch, "COMP-02"), bad, None)
    assert any(p.startswith("K12") for p in problems)
    good = bundle(("modules/chat/src/chat/service.py", "from chat.domain import Room\n"))
    assert not any(p.startswith("K12") for p in stage_with(arch).check(task, ctx_for(arch, "COMP-02"), good, None))
    web = {"layout": WEB, "components": [{"id": "COMP-01", "name": "Leave", "kind": "backend", "module_path": "backend/app/leave/"},
                                         {"id": "COMP-02", "name": "Notes", "kind": "backend", "module_path": "backend/app/notes/"}]}
    same = bundle(("backend/app/notes/service.py", "from backend.app.leave.service import x\n"))
    assert not any(p.startswith("K12") for p in stage_with(web).check(task, ctx_for(web, "COMP-02"), same, None))


def test_prompt_block_names_the_isolation_rule():
    assert "K12" in L.prompt_block(MM) and "K12" not in L.prompt_block(WEB)


# ---- finding 15: layout paths stay inside the repository -----------------------------------------------

@pytest.mark.parametrize("over", [
    {"brand_dir": "../../outside/"},
    {"brand_dir": "C:/Users/someone/"},
    {"brand_dir": "/etc/brand/"},
    {"brand_dir": "~/brand/"},
    {"packaging": {"dockerfile": "..\\..\\Dockerfile"}},
    {"docs": {"root": "/tmp/docs/"}},
    {"docs": {"fallback": "docs/../../x/"}},
    {"release": {"infra_dir": "d:\\infra\\"}},
    {"app_entry": {"file": "../main.py"}},
    {"app_entry": {"import_root": "/abs/"}},
    {"app_entry": {"shell": ["apps/api/src/api/main.py", "../../**"]}},
    {"python": {"pythonpath": ["..", "."]}},
    {"python": {"testpaths": ["/tests"]}},
    {"python": {"coverage": ["C:backend"]}},
    {"components": {"backend": [{"code": "../{path}"}]}},
    {"components": {"backend": [{"code": "backend/app/{path}", "tests": "../tests/{slug}/"}]}},
    {"components": {"backend": [{"code": "backend/app/{path}", "ux": "/ux/"}]}},
    {"components": {"backend": [{"code": "backend/app/{path}", "migrations": "../m/"}]}},
    {"components": {"backend": [{"code": "backend/app/{path}", "contract_tests": "../ct/"}]}},
    {"components": {"backend": [{"code": "backend/app/{path}", "docs": "C:\\docs\\"}]}},
    {"components": {"backend": [{"code": "backend/app/{path}", "import_root": "../"}]}},
    {"components": {"backend": [{"code": "backend/app/{path}", "files": {"router": "../../router.py"}}]}},
])
def test_unsafe_layout_paths_are_rejected(tmp_path, over):
    assert PL.validate(L.merge(WEB, over))
    (tmp_path / ".agentic").mkdir()
    (tmp_path / PL.LAYOUT_FILE).write_text(yaml.safe_dump({"extends": "python-web-v1", **over}), encoding="utf-8")
    with pytest.raises(ValueError, match="inside the repository"):
        PL.repo_layout(tmp_path)


def test_safe_repository_layout_is_accepted(tmp_path):
    (tmp_path / ".agentic").mkdir()
    (tmp_path / PL.LAYOUT_FILE).write_text(yaml.safe_dump({"extends": "modular-monorepo", "brand_dir": "apps/web/brand/"}),
                                           encoding="utf-8")
    assert PL.repo_layout(tmp_path)["brand_dir"] == "apps/web/brand/"


def test_extends_cannot_name_a_file_outside_the_profiles(tmp_path):
    (tmp_path / ".agentic").mkdir()
    (tmp_path / PL.LAYOUT_FILE).write_text(yaml.safe_dump({"extends": "../layouts/python-web-v1"}), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown repository layout"):
        PL.repo_layout(tmp_path)


def test_shipped_profiles_are_valid():
    for name in L.profile_names():
        assert PL.validate(L.load_profile(name)) == [], name


# ---- python-web-v1 unchanged ---------------------------------------------------------------------------

def test_python_web_v1_paths_unchanged():
    comp = {"kind": "backend", "module_path": "backend/app/leave/", "name": "Leave service"}
    cp = L.component_paths(WEB, comp)
    assert (cp["code"], cp["import_root"], cp["package"], cp["tests"], cp["migrations"], cp["contract_tests"]) == (
        "backend/app/leave/", "", "backend.app.leave", "tests/leave-service/", "backend/app/leave/migrations/",
        "tests/leave-service-contract/")
    assert L.packaging(WEB) == {"dockerfile": "Dockerfile", "compose": "compose.yaml", "requirements": "requirements.txt",
                                "env_example": ".env.example", "release_notes": "RELEASE_NOTES.md", "health": "backend/app/health.py"}
    assert WEB["brand_dir"] == "frontend/brand/" and WEB["docs"] == {"root": "docs/", "fallback": "docs/agentic/"}


# ---- nit 5: generator scripts write the current skill versions -------------------------------------------

def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("script", ["gen_build_agents", "gen_integration_agent"])
def test_generator_versions_match_skill_yaml(script):
    module = load_script(script)
    assert set(module.VERSIONS) == set(module.SKILLS)
    for name, version in module.VERSIONS.items():
        text = (ROOT / "skills" / name / "skill.yaml").read_text(encoding="utf-8")
        assert re.search(rf"^version: {re.escape(version)}$", text, re.MULTILINE), name
