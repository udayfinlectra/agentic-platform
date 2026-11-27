import copy
import json

import pytest

from governance.requirements_checks import check_requirements
from governance.urs_checks import failures
from platform_core.gates import GateDecision, RecordingGates, ScriptedGates
from platform_core.llm import LLMGateway, parse_config
from platform_core.llm.adapters.fake import FakeAdapter
from platform_core.llm.credentials import EnvCredentials
from platform_core.runstore import RunStore
from platform_core.scheduler import RunPlan, Scheduler
from platform_core.stages import requirements as req_stage
from platform_core.stages import urs as urs_stage
from platform_core.stages.base import StageFailed, chain_hooks
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.requirements import RequirementsStage, render_markdown, requirements_executor
from tests import test_urs_stage as U

APPROVED_URS = urs_stage.apply_answers(U.good_urs(), {"OQ-001": "Yes, until approved", "OQ-002": "7 years"}, "po")

ANALYSIS = {
    "functional": [
        {"id": "FR-001", "statement": "The system shall let an employee submit a leave request with a start date, end date and reason.",
         "urs_refs": ["URS-001"], "priority": "must", "actor_ids": ["ACT-1"]},
        {"id": "FR-002", "statement": "The system shall let a manager approve a pending request.", "urs_refs": ["URS-002"],
         "priority": "must", "actor_ids": ["ACT-2"]},
        {"id": "FR-003", "statement": "The system shall let a manager reject a pending request with a reason.", "urs_refs": ["URS-002"],
         "priority": "must", "actor_ids": ["ACT-2"]},
    ],
    "non_functional": [
        {"id": "NFR-001", "category": "performance", "statement": "The request list shall load quickly for managers at peak.",
         "metric": "p95 < 2 s at 50 concurrent users", "urs_refs": ["URS-003"], "priority": "should"},
    ],
    "data_entities": [
        {"name": "Employee", "description": "A person who requests leave", "attributes": [
            {"name": "name", "type": "string", "required": True, "description": "Full name"}],
         "relations": [{"target": "LeaveRequest", "kind": "one_to_many", "description": "submits"}]},
        {"name": "LeaveRequest", "description": "A request for days off", "attributes": [
            {"name": "start_date", "type": "date", "required": True, "description": "First day"},
            {"name": "status", "type": "enum", "required": True, "description": "pending, approved, rejected"}],
         "relations": [{"target": "Employee", "kind": "many_to_one", "description": "belongs to"}]},
    ],
    "api_needs": [
        {"id": "API-001", "operation": "submit leave request", "purpose": "create a request", "inputs": ["start_date", "end_date"],
         "outputs": ["request id"], "fr_refs": ["FR-001"]},
        {"id": "API-002", "operation": "decide on request", "purpose": "approve or reject", "inputs": ["request id", "decision"],
         "outputs": ["new status"], "fr_refs": ["FR-002", "FR-003"]},
    ],
    "notes": [],
}


def criteria_for(fr_ids):
    return {"criteria": [{"fr_id": f, "scenario": f"{f} happy path", "given": "a logged-in employee with 10 days left",
                          "when": "they act", "then": "the request is stored with status pending and shown to the manager"}
                         for f in fr_ids]}


def scripted(analysis_queue=None, drop_ac_for=()):
    queue = [copy.deepcopy(a) for a in (analysis_queue or [])]
    log = []

    def script(call):
        if "# Skill: requirements-analysis" in call.system:
            log.append(("analysis", call.user))
            return copy.deepcopy(queue.pop(0)) if queue else copy.deepcopy(ANALYSIS)
        if "# Skill: acceptance-criteria" in call.system:
            batch = json.loads(call.user.split("<functional_requirements>\n")[1].split("\n</functional_requirements>")[0])
            ids = [f["id"] for f in batch if f["id"] not in drop_ac_for]
            log.append(("ac", ids))
            return criteria_for(ids)
        raise AssertionError("unexpected skill")

    return script, log


def gateway_with(script):
    cfg = parse_config({"providers": {"fake": {"adapter": "fake"}},
                        "profiles": {"author": {"provider": "fake", "model": "m", "price": {"input": 4, "output": 20}}},
                        "agents": {"default": "author"}}, env={})
    gw = LLMGateway(cfg, credentials=EnvCredentials({}))
    gw.use_adapter("fake", FakeAdapter(cfg.providers["fake"], script=script))
    return gw


def assembled():
    stage = RequirementsStage(GatewayCaller(gateway_with(lambda c: None)))
    return stage.assemble("run-1", APPROVED_URS, copy.deepcopy(ANALYSIS), criteria_for(["FR-001", "FR-002", "FR-003"])["criteria"])


# ---- checks -------------------------------------------------------------------------------

def test_good_requirements_pass_all_ten_checks_and_trace_both_ways():
    req = assembled()
    results = check_requirements(APPROVED_URS, req)
    assert [r.id for r in results] == [f"R{i:02d}" for i in range(1, 11)] and all(r.ok for r in results)
    assert req["trace"] == {"URS-001": ["FR-001"], "URS-002": ["FR-002", "FR-003"], "URS-003": ["NFR-001"]}
    assert [a["id"] for a in req["acceptance_criteria"]] == ["AC-001", "AC-002", "AC-003"]


@pytest.mark.parametrize("mutate,check", [
    (lambda r: r["functional"].pop(0) and r["acceptance_criteria"].pop(0), "R02"),
    (lambda r: r["functional"][0].update(urs_refs=["URS-099"]), "R03"),
    (lambda r: r["non_functional"].clear(), "R04"),
    (lambda r: r["acceptance_criteria"].pop(), "R05"),
    (lambda r: r["acceptance_criteria"][0].update(then="it works as expected"), "R06"),
    (lambda r: r["non_functional"][0].update(metric="fast enough"), "R07"),
    (lambda r: r["api_needs"][0].update(fr_refs=["FR-009"]), "R08"),
    (lambda r: r["data_entities"][0]["relations"][0].update(target="Payroll"), "R09"),
    (lambda r: r["functional"][2].update(statement=r["functional"][1]["statement"]), "R10"),
    (lambda r: r.pop("trace"), "R01"),
])
def test_each_check_catches_its_problem(mutate, check):
    req = assembled()
    mutate(req)
    assert any(f.startswith(check) for f in failures(check_requirements(APPROVED_URS, req)))


# ---- stage --------------------------------------------------------------------------------

async def test_analysis_then_acceptance_batches_in_parallel():
    script, log = scripted()
    req, attempts, cost, calls = await RequirementsStage(GatewayCaller(gateway_with(script)), ac_batch=2).run("run-1", APPROVED_URS)
    assert attempts == 1 and cost > 0
    assert log[0][0] == "analysis" and sorted(i for kind, ids in log[1:] for i in ids) == ["FR-001", "FR-002", "FR-003"]
    assert [ids for kind, ids in log[1:]] in (  # 3 FRs in batches of 2 -> two acceptance sub-agents
        [["FR-001", "FR-002"], ["FR-003"]], [["FR-003"], ["FR-001", "FR-002"]])
    assert len(calls) == 3 and req["urs_sha256"] and "resolved_questions" in json.loads(log[0][1].split("<approved_urs>\n")[1].split("\n</approved_urs>")[0])


async def test_coverage_gap_goes_back_to_the_analyst():
    gap = copy.deepcopy(ANALYSIS)
    gap["non_functional"] = []
    script, log = scripted(analysis_queue=[gap])
    req, attempts, _, _ = await RequirementsStage(GatewayCaller(gateway_with(script))).run("run-1", APPROVED_URS)
    assert attempts == 2 and len(req["non_functional"]) == 1
    second = [u for kind, u in log if kind == "analysis"][1]
    assert "R04 coverage: URS-003 (non-functional) is not covered" in second


async def test_missing_acceptance_criteria_exhaust_retries():
    script, _ = scripted(drop_ac_for=("FR-003",))
    with pytest.raises(StageFailed, match="R05"):
        await RequirementsStage(GatewayCaller(gateway_with(script)), max_attempts=2).run("run-1", APPROVED_URS)


def test_markdown_lists_requirements_criteria_entities_api_and_trace():
    md = render_markdown(assembled(), APPROVED_URS)
    for text in ("### FR-001 (must)", "**AC-001", "Given a logged-in employee", "| NFR-001 | performance |",
                 "**LeaveRequest**", "| API-002 | decide on request |", "| URS-002 |", "FR-002, FR-003"):
        assert text in md


# ---- S2 -> S3 through the scheduler with both gates ---------------------------------------

async def test_urs_then_requirements_with_gates(tmp_path):
    store = RunStore.create(tmp_path, "run-1", need=U.NEED)
    urs_script, _ = U.scripted()
    req_script, _ = scripted()

    def script(call):
        return req_script(call) if "a03" in call.system or "Requirements Analyst" in call.system else urs_script(call)

    caller = GatewayCaller(gateway_with(script))
    executors = {"S2": urs_stage.urs_executor(urs_stage.URSStage(caller), U.NEED),
                 "S3": requirements_executor(RequirementsStage(caller), store)}

    async def router(ctx):
        return await executors[ctx.task.stage](ctx)

    plan = RunPlan.from_dict({
        "run_id": "run-1", "work_type": "new_development", "topic_branch": "feature/initial-setup", "budget_usd": 5,
        "stages": [{"name": "S2", "gate": "G-URS"}, {"name": "S3", "gate": "G-REQ"}],
        "tasks": [{"id": "urs", "stage": "S2", "agent_id": "a01-urs-author"},
                  {"id": "requirements", "stage": "S3", "agent_id": "a03-requirements", "depends_on": ["urs"]}],
    })
    reviewer = ScriptedGates({
        "G-URS": [GateDecision("approve", reviewer="po", data={"answers": {"OQ-001": "Yes, until approved", "OQ-002": "7 years"}})],
        "G-REQ": [GateDecision("request_changes", comment="Split approve and reject"), GateDecision("approve", reviewer="po")],
    })
    gates = RecordingGates(urs_stage.URSAnswerGuard(reviewer, store), store)
    hooks = chain_hooks(urs_stage.finalize_on_approval(store), req_stage.finalize_on_approval(store))
    result = await Scheduler(plan, router, gates, store=store, on_stage_approved=hooks).run()

    assert result.status == "completed", result.reason
    assert store.read_artifact("requirements_approved")["urs_sha256"] == store.artifact_hash("urs_approved")
    assert (store.path / "docs" / "requirements.md").exists() and (store.path / "memory" / "S3-requirements.md").exists()
    assert [r.round for r in reviewer.requests if r.gate == "G-REQ"] == [1, 2]
