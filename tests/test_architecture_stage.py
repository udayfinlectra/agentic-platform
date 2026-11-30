import copy

import pytest
import yaml

from governance.architecture_checks import check_architecture
from governance.urs_checks import failures
from platform_core.gates import GateDecision, RecordingGates, ScriptedGates
from platform_core.runstore import RunStore
from platform_core.scheduler import RunPlan, Scheduler
from platform_core.stages import architecture as arch_stage
from platform_core.stages.architecture import ArchitectureStage, load_stack, render_markdown
from platform_core.stages.base import StageFailed
from platform_core.stages.callers import GatewayCaller
from tests import test_requirements_stage as R

URS = R.APPROVED_URS
REQ = R.assembled()
ROOTS = list(load_stack()["module_roots"].values())

SOLUTION = {
    "components": [
        {"id": "COMP-01", "name": "Leave service", "kind": "backend", "responsibility": "Leave requests and decisions",
         "module_path": "backend/app/leave/", "fr_refs": ["FR-001", "FR-002", "FR-003"], "nfr_refs": ["NFR-001"], "depends_on": ["COMP-02"]},
        {"id": "COMP-02", "name": "Auth middleware", "kind": "middleware", "responsibility": "Sessions and roles",
         "module_path": "backend/app/middleware/auth/", "fr_refs": [], "nfr_refs": [], "depends_on": []},
        {"id": "COMP-03", "name": "Leave screens", "kind": "frontend", "responsibility": "Request and decide screens",
         "module_path": "frontend/leave/", "fr_refs": ["FR-001", "FR-002", "FR-003"], "nfr_refs": [], "depends_on": ["COMP-01"]},
    ],
    "decisions": [{"title": "Status as enum", "decision": "LeaveRequest.status is an enum", "rationale": "Simple state machine"}],
    "nfr_mapping": [{"nfr_id": "NFR-001", "approach": "Indexed query, paginated list", "component_ids": ["COMP-01"]}],
    "app_entry": {"module": "backend.app.leave.main", "object": "app", "component_id": "COMP-01"},
}
DATA = {"entities": [
    {"name": "Employee", "table": "employees", "fields": [
        {"name": "id", "type": "uuid", "nullable": False, "primary_key": True, "references": ""},
        {"name": "name", "type": "string", "nullable": False, "primary_key": False, "references": ""}]},
    {"name": "LeaveRequest", "table": "leave_requests", "fields": [
        {"name": "id", "type": "uuid", "nullable": False, "primary_key": True, "references": ""},
        {"name": "employee_id", "type": "foreign_key", "nullable": False, "primary_key": False, "references": "employees.id"},
        {"name": "status", "type": "enum", "nullable": False, "primary_key": False, "references": ""}]},
]}
API = {"endpoints": [
    {"method": "POST", "path": "/api/leave-requests", "summary": "Submit", "component_id": "COMP-01", "need_refs": ["API-001"],
     "fr_refs": ["FR-001"], "request_fields": ["start_date", "end_date"], "response_fields": ["id", "status"], "auth": "user"},
    {"method": "POST", "path": "/api/leave-requests/{id}/approve", "summary": "Approve (manager role)", "component_id": "COMP-01",
     "need_refs": ["API-002"], "fr_refs": ["FR-002"], "request_fields": [], "response_fields": ["status"], "auth": "role"},
    {"method": "POST", "path": "/api/leave-requests/{id}/reject", "summary": "Reject (manager role)", "component_id": "COMP-01",
     "need_refs": ["API-002"], "fr_refs": ["FR-003"], "request_fields": ["reason"], "response_fields": ["status"], "auth": "role"},
]}
SECURITY = {"threats": [
    {"stride": "information_disclosure", "asset": "Other employees' requests", "threat": "IDOR on /api/leave-requests/{id}",
     "mitigation": "Handlers check ownership or manager relation", "nfr_refs": [], "component_ids": ["COMP-01", "COMP-02"]},
    {"stride": "spoofing", "asset": "Session", "threat": "Stolen cookie", "mitigation": "HttpOnly, SameSite=Lax, 8 h expiry",
     "nfr_refs": [], "component_ids": ["COMP-02"]},
]}
DEPLOY = {"services": [
    {"name": "app", "image": "", "build_context": ".", "ports": ["8000:8000"], "depends_on": ["db"],
     "env_vars": ["DATABASE_URL", "SESSION_SECRET"], "component_ids": ["COMP-01", "COMP-02", "COMP-03"]},
    {"name": "db", "image": "postgres:16", "build_context": "", "ports": ["5432:5432"], "depends_on": [], "env_vars": ["POSTGRES_PASSWORD"],
     "component_ids": []},
], "volumes": ["db-data"]}
OUTPUT = {"solution-architecture": SOLUTION, "data-modeling": DATA, "api-design": API, "security-architecture": SECURITY,
          "deployment-architecture": DEPLOY}


def scripted(overrides=None):
    overrides = {k: list(v) for k, v in (overrides or {}).items()}
    log = []

    def script(call):
        skill = next(s for s in OUTPUT if f"# Skill: {s}" in call.system)
        log.append((skill, call.user))
        queue = overrides.get(skill)
        return copy.deepcopy(queue.pop(0) if queue else OUTPUT[skill])

    return script, log


def stage_with(script, **kw):
    return ArchitectureStage(GatewayCaller(R.gateway_with(script)), **kw)


async def designed():
    script, _ = scripted()
    arch, openapi, *_ = await stage_with(script).run(URS, REQ)
    return arch, openapi


async def test_solution_first_then_four_skills_in_parallel_and_ids_assigned():
    script, log = scripted()
    arch, openapi, attempts, cost, calls = await stage_with(script).run(URS, REQ, run_id="run-1")
    assert log[0][0] == "solution-architecture" and {s for s, _ in log[1:]} == set(OUTPUT) - {"solution-architecture"}
    assert all("<components>" in u for _, u in log[1:]) and "<approved_stack>" in log[0][1]
    assert [e["id"] for e in arch["endpoints"]] == ["EP-001", "EP-002", "EP-003"]
    assert [t["test_id"] for t in arch["threats"]] == ["SEC-TEST-001", "SEC-TEST-002"]
    assert arch["stack"]["name"] == "python-web-v1" and attempts == 1 and len(calls) == 5 and cost > 0
    assert openapi["paths"]["/api/leave-requests/{id}/approve"]["post"]["parameters"][0]["name"] == "id"


async def test_good_architecture_passes_all_twelve_checks():
    arch, _ = await designed()
    results = check_architecture(REQ, arch, ROOTS)
    assert [r.id for r in results] == [f"A{i:02d}" for i in range(1, 13)] and all(r.ok for r in results)
    assert arch["app_entry"] == {"module": "backend.app.leave.main", "object": "app", "component_id": "COMP-01"}


@pytest.mark.parametrize("entry, problem", [
    (None, "app_entry is missing"),
    ({"module": "backend.app.leave.main", "object": "app", "component_id": "COMP-09"}, "is not a component"),
    ({"module": "frontend.leave.main", "object": "app", "component_id": "COMP-03"}, "must be a backend component"),
    ({"module": "backend.app.main", "object": "app", "component_id": "COMP-01"}, "must be inside COMP-01"),
])
async def test_a12_app_entry_must_name_a_file_of_its_backend_component(entry, problem):
    arch, _ = await designed()
    arch = {**arch, "app_entry": entry} if entry else {k: v for k, v in arch.items() if k != "app_entry"}
    a12 = next(r for r in check_architecture(REQ, arch, ROOTS) if r.id == "A12")
    assert not a12.ok and problem in " ".join(a12.problems)


@pytest.mark.parametrize("mutate,check", [
    (lambda a: [c.update(fr_refs=[]) for c in a["components"] if c["id"] in ("COMP-01", "COMP-03")], "A02"),
    (lambda a: a["nfr_mapping"].clear(), "A03"),
    (lambda a: a["components"][1].update(depends_on=["COMP-03"]), "A04"),
    (lambda a: a["components"][1].update(module_path="backend/app/leave/auth/"), "A05"),
    (lambda a: a["components"][2].update(module_path="src/ui/"), "A05"),
    (lambda a: a["data_model"].pop(0), "A06"),
    (lambda a: a["endpoints"].pop(0), "A07"),
    (lambda a: a["endpoints"][2].update(path="/api/leave-requests/{id}/approve"), "A08"),
    (lambda a: a["threats"][0].update(mitigation=""), "A09"),
    (lambda a: a["deployment"]["services"][1].update(ports=["8000:5432"]), "A10"),
    (lambda a: a["deployment"]["services"][0].update(env_vars=["DATABASE_URL=postgres://x"]), "A10"),
    (lambda a: a["decisions"].clear(), "A11"),
])
async def test_each_check_catches_its_problem(mutate, check):
    arch, _ = await designed()
    arch = copy.deepcopy(arch)
    mutate(arch)
    assert any(f.startswith(check) for f in failures(check_architecture(REQ, arch, ROOTS)))


async def test_overlapping_module_paths_go_back_to_the_architect():
    nested = copy.deepcopy(SOLUTION)
    nested["components"][1]["module_path"] = "backend/app/leave/auth/"
    script, log = scripted({"solution-architecture": [nested]})
    arch, _, attempts, _, _ = await stage_with(script).run(URS, REQ)
    assert attempts == 2 and arch["components"][1]["module_path"] == "backend/app/middleware/auth/"
    assert "A05 module paths" in [u for s, u in log if s == "solution-architecture"][1]


async def test_unserved_api_need_exhausts_retries():
    partial = {"endpoints": API["endpoints"][:1]}
    script, _ = scripted({"api-design": [partial, partial]})
    with pytest.raises(StageFailed, match="A07"):
        await stage_with(script, max_attempts=2).run(URS, REQ)


async def test_openapi_and_markdown():
    arch, openapi = await designed()
    assert openapi["openapi"] == "3.1.0" and set(openapi["paths"]) == {e["path"] for e in arch["endpoints"]}
    assert openapi["paths"]["/api/leave-requests"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]
    md = render_markdown(arch, URS["title"])
    for text in ("```mermaid", "flowchart LR", "erDiagram", "| EP-002 | POST |", "| THR-001 |", "SEC-TEST-002", "### ADR-01"):
        assert text in md


async def test_g_arch_finalizes_docs(tmp_path):
    store = RunStore.create(tmp_path, "run-1")
    store.write_artifact("urs_approved", URS)
    store.write_artifact("requirements_approved", REQ)
    script, _ = scripted()
    plan = RunPlan.from_dict({"run_id": "run-1", "work_type": "new_development", "topic_branch": "feature/initial-setup",
                              "budget_usd": 5, "stages": [{"name": "S4", "gate": "G-ARCH"}],
                              "tasks": [{"id": "architecture", "stage": "S4", "agent_id": "a18-architect"}]})
    gates = RecordingGates(ScriptedGates({"G-ARCH": [GateDecision("approve", reviewer="tl")]}), store)
    result = await Scheduler(plan, arch_stage.architecture_executor(stage_with(script), store), gates, store=store,
                             on_stage_approved=arch_stage.finalize_on_approval(store)).run()
    assert result.status == "completed"
    docs = store.path / "docs" / "architecture"
    assert yaml.safe_load((docs / "openapi.yaml").read_text(encoding="utf-8"))["openapi"] == "3.1.0"
    assert "## Threat model" in (docs / "overview.md").read_text(encoding="utf-8")
    assert store.read_artifact("architecture_approved")["requirements_sha256"] == store.artifact_hash("requirements_approved")


async def test_components_live_under_their_own_root_and_never_in_tests():
    arch, _ = await designed()
    backend = next(c for c in arch["components"] if c["kind"] == "backend")
    backend["module_path"] = "tests/"
    problems = [p for p in failures(check_architecture(REQ, arch, ROOTS)) if p.startswith("A05")]
    assert problems and "reserved" in problems[0] and "Do not model tests" in problems[0]
    arch, _ = await designed()
    frontend = next(c for c in arch["components"] if c["kind"] == "frontend")
    frontend["module_path"] = "backend/app/screens/"
    problems = [p for p in failures(check_architecture(REQ, arch, ROOTS)) if p.startswith("A05")]
    assert problems and "does not fit the python-web-v1 layout: use frontend/{path}" in problems[0]
