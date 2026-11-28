import copy
import json

import httpx
import pytest

from governance.urs_checks import check_urs, failures
from platform_core.gates import GateDecision, RecordingGates, ScriptedGates
from platform_core.langflow import LangflowClient
from platform_core.langflow.setup import install_flows
from platform_core.llm import LLMGateway, parse_config
from platform_core.llm.adapters.fake import FakeAdapter
from platform_core.llm.credentials import EnvCredentials
from platform_core.runstore import RunStore
from platform_core.scheduler import RunPlan, Scheduler, TaskOutcome
from platform_core.skills import SkillCatalog, SkillError
from platform_core.stages.callers import GatewayCaller, LangflowCaller
from platform_core.stages.urs import (
    StageFailed,
    URSAnswerGuard,
    URSInput,
    URSStage,
    apply_answers,
    finalize_on_approval,
    merge,
    missing_answers,
    render_markdown,
    urs_executor,
)
from tests.fake_langflow import FakeLangflow

NEED = "Employees request leave; managers approve or reject; HR sees balances."

SCOPE = {
    "title": "Leave requests", "summary": "Employees request leave and managers decide.",
    "actors": [{"id": "ACT-1", "name": "Employee", "description": "Requests leave"},
               {"id": "ACT-2", "name": "Manager", "description": "Approves or rejects"}],
    "scope_in": ["Submit leave request", "Approve or reject"], "scope_out": ["Payroll"],
    "constraints": [], "glossary": [{"term": "Balance", "definition": "Remaining leave days"}],
    "open_questions": [{"question": "Can requests be cancelled?", "why_it_matters": "Changes the workflow"}],
}
FUNCTIONAL = {
    "requirements": [
        {"type": "functional", "category": "feature", "statement": "An employee shall be able to submit a leave request with start and end dates.",
         "rationale": "Core need", "priority": "must", "actor_ids": ["ACT-1"], "acceptance_hint": "Request appears for the manager"},
        {"type": "functional", "category": "feature", "statement": "A manager shall be able to approve or reject a pending request.",
         "rationale": "Decision", "priority": "must", "actor_ids": ["ACT-2"], "acceptance_hint": "Status changes"},
    ],
    "assumptions": ["One approver per employee"],
    "open_questions": [{"question": "Can requests be cancelled?", "why_it_matters": "duplicate on purpose"}],
}
NFR = {
    "requirements": [
        {"type": "non_functional", "category": "performance", "statement": "The system shall show the request list within 2 seconds for 50 concurrent users.",
         "rationale": "Usable at peak", "priority": "should", "actor_ids": [], "acceptance_hint": "Load test p95 < 2 s"},
    ],
    "assumptions": ["50 concurrent users at peak"],
    "open_questions": [{"question": "How long must leave history be kept?", "why_it_matters": "Retention law"}],
}
PASS = {"verdict": "pass", "summary": "Sound.", "findings": []}


def skill_of(system: str) -> str:
    for name in ("urs-scope", "urs-writing", "nfr-elicitation", "urs-validation"):
        if f"# Skill: {name}" in system:
            return name
    raise AssertionError("no skill in system prompt")


def scripted(overrides=None):
    """Return (script, log). overrides: skill -> list of outputs to use first."""
    overrides = {k: list(v) for k, v in (overrides or {}).items()}
    defaults = {"urs-scope": SCOPE, "urs-writing": FUNCTIONAL, "nfr-elicitation": NFR, "urs-validation": PASS}
    log = []

    def script(call):
        skill = skill_of(call.system)
        log.append((skill, call.user))
        queue = overrides.get(skill)
        return copy.deepcopy(queue.pop(0) if queue else defaults[skill])

    return script, log


def gateway_with(script):
    cfg = parse_config({
        "providers": {"fake": {"adapter": "fake"}},
        "profiles": {"author": {"provider": "fake", "model": "m", "price": {"input": 4, "output": 20}},
                     "checker": {"provider": "fake", "model": "m"}},
        "agents": {"default": "author", "a01-urs-author": "author", "a02-urs-validator": "checker"},
    }, env={})
    gw = LLMGateway(cfg, credentials=EnvCredentials({}))
    gw.use_adapter("fake", FakeAdapter(cfg.providers["fake"], script=script))
    return gw


def good_urs():
    return merge("run-1", SCOPE, FUNCTIONAL, NFR)


# ---- skills -------------------------------------------------------------------------------

def test_system_prompt_is_role_plus_skill_and_mapping_is_enforced():
    catalog = SkillCatalog()
    prompt = catalog.system_prompt("a01-urs-author", "nfr-elicitation")
    assert "# A1 URS Author" in prompt and "# Skill: nfr-elicitation" in prompt
    with pytest.raises(SkillError, match="not mapped"):
        catalog.system_prompt("a01-urs-author", "urs-validation")
    assert catalog.skill("urs-writing").schema()["required"] == ["requirements", "assumptions", "open_questions"]


# ---- checks -------------------------------------------------------------------------------

def test_merged_urs_passes_all_twelve_checks():
    results = check_urs(good_urs())
    assert [r.id for r in results] == [f"C{i:02d}" for i in range(1, 13)] and all(r.ok for r in results)


@pytest.mark.parametrize("mutate,check", [
    (lambda u: u["requirements"][0].update(statement="The system shall be fast and easy."), "C08"),
    (lambda u: u["requirements"][2].update(statement="The system shall be secure."), "C09"),
    (lambda u: u["requirements"][1].update(id="URS-009"), "C06"),
    (lambda u: u["requirements"][0].update(actor_ids=["ACT-9"]), "C03"),
    (lambda u: u["requirements"][1].update(statement=u["requirements"][0]["statement"]), "C12"),
    (lambda u: u["requirements"][0].update(statement="Employees submit requests."), "C07"),
    (lambda u: u["requirements"][0].update(rationale=" "), "C10"),
    (lambda u: u["scope"].update({"in": []}), "C04"),
    (lambda u: u.pop("glossary"), "C01"),
])
def test_each_check_catches_its_problem(mutate, check):
    urs = good_urs()
    mutate(urs)
    assert any(f.startswith(check) for f in failures(check_urs(urs)))


# ---- stage --------------------------------------------------------------------------------

async def test_stage_runs_scope_then_two_parallel_skills_then_validator():
    script, log = scripted()
    outcome = await URSStage(GatewayCaller(gateway_with(script))).run(URSInput("run-1", NEED), run_id="run-1")
    order = [s for s, _ in log]
    assert order[0] == "urs-scope" and set(order[1:3]) == {"urs-writing", "nfr-elicitation"} and order[3] == "urs-validation"
    urs = outcome.urs
    assert [r["id"] for r in urs["requirements"]] == ["URS-001", "URS-002", "URS-003"]
    assert [r["type"] for r in urs["requirements"]] == ["functional", "functional", "non_functional"]
    assert [q["id"] for q in urs["open_questions"]] == ["OQ-001", "OQ-002"]  # duplicate question merged
    assert "<agreed_scope>" in log[1][1] and NEED in log[0][1]
    assert outcome.attempts == 1 and outcome.cost_usd > 0 and len(outcome.calls) == 4


async def test_failed_checks_go_back_to_the_author_with_feedback():
    vague = copy.deepcopy(FUNCTIONAL)
    vague["requirements"][0]["statement"] = "The system shall be fast."
    script, log = scripted({"urs-writing": [vague]})
    outcome = await URSStage(GatewayCaller(gateway_with(script))).run(URSInput("run-1", NEED))
    assert outcome.attempts == 2
    second_scope_input = [u for s, u in log if s == "urs-scope"][1]
    assert "C08 vague words" in second_scope_input and "<review_feedback>" in second_scope_input


async def test_validator_fail_goes_back_to_the_author():
    fail = {"verdict": "fail", "summary": "Missing cancellation.", "findings": [
        {"severity": "critical", "requirement_ids": [], "issue": "No cancel flow", "suggestion": "Add cancellation"}]}
    script, log = scripted({"urs-validation": [fail]})
    outcome = await URSStage(GatewayCaller(gateway_with(script))).run(URSInput("run-1", NEED))
    assert outcome.attempts == 2 and outcome.report["verdict"] == "pass"
    assert "No cancel flow" in [u for s, u in log if s == "urs-scope"][1]


async def test_failed_automated_checks_on_every_attempt_raise_e2():
    vague = copy.deepcopy(NFR)
    vague["requirements"][0]["statement"] = "The system shall be fast"
    script, _ = scripted({"nfr-elicitation": [vague, vague]})
    with pytest.raises(StageFailed, match="E2"):
        await URSStage(GatewayCaller(gateway_with(script)), max_attempts=2).run(URSInput("run-1", NEED))


async def test_validator_still_objecting_on_the_last_attempt_goes_to_the_gate_flagged():
    from platform_core.scheduler import TaskContext, TaskSpec
    from platform_core.stages.urs import urs_executor

    fail = {"verdict": "fail", "summary": "x", "findings": [{"severity": "major", "requirement_ids": [], "issue": "bad", "suggestion": "fix"}]}
    script, _ = scripted({"urs-validation": [fail, fail]})
    outcome = await URSStage(GatewayCaller(gateway_with(script)), max_attempts=2).run(URSInput("run-1", NEED))
    assert outcome.attempts == 2 and outcome.report["verdict"] == "fail"
    script, _ = scripted({"urs-validation": [fail, fail]})
    task = TaskContext("r", TaskSpec("urs", "S2", "a01-urs-author"), 1, None)
    out = await urs_executor(URSStage(GatewayCaller(gateway_with(script))), NEED)(task)
    assert "VALIDATOR STILL OBJECTS after 2 attempts (0 critical, 1 major, 0 minor)" in out.summary


async def test_needs_clarification_reaches_the_gate():
    clar = {"verdict": "needs_clarification", "summary": "Confirm peak load.", "findings": []}
    script, _ = scripted({"urs-validation": [clar]})
    outcome = await URSStage(GatewayCaller(gateway_with(script))).run(URSInput("run-1", NEED))
    assert outcome.attempts == 1 and outcome.report["verdict"] == "needs_clarification"


# ---- markdown and answers -----------------------------------------------------------------

def test_markdown_has_every_section():
    md = render_markdown(good_urs(), PASS)
    for heading in ("# URS: Leave requests", "## Actors", "## Functional requirements", "## Non-functional requirements",
                    "## Assumptions", "## Open questions", "## Glossary", "## Validator review"):
        assert heading in md
    assert "| URS-001 |" in md and "Employee" in md


def test_answers_are_required_and_folded_in():
    urs = good_urs()
    assert missing_answers(urs, {"OQ-001": "yes"}) == ["OQ-002"]
    with pytest.raises(ValueError, match="OQ-002"):
        apply_answers(urs, {"OQ-001": "yes"}, "po")
    approved = apply_answers(urs, {"OQ-001": "Yes, before approval", "OQ-002": "7 years"}, "po")
    assert approved["open_questions"] == [] and approved["resolved_questions"][1]["answer"] == "7 years"
    assert all(r.ok for r in check_urs(approved))


# ---- through the scheduler with G-URS -----------------------------------------------------

def two_stage_plan():
    return RunPlan.from_dict({
        "run_id": "run-1", "work_type": "enhancement", "topic_branch": "feature/leave", "budget_usd": 5,
        "stages": [{"name": "S2", "gate": "G-URS"}, {"name": "S3", "gate": None}],
        "tasks": [{"id": "urs", "stage": "S2", "agent_id": "a01-urs-author"},
                  {"id": "req", "stage": "S3", "agent_id": "a03-requirements", "depends_on": ["urs"]}],
    })


async def test_g_urs_needs_answers_then_finalizes(tmp_path):
    store = RunStore.create(tmp_path, "run-1", need=NEED)
    script, _ = scripted()
    stage = URSStage(GatewayCaller(gateway_with(script)))
    urs_exec = urs_executor(stage, NEED)
    ran = []

    async def router(ctx):
        if ctx.task.stage == "S2":
            return await urs_exec(ctx)
        ran.append(ctx.task.id)
        assert store.read_artifact("urs_approved")["resolved_questions"]  # S3 sees the approved URS
        return TaskOutcome()

    reviewer = ScriptedGates({"G-URS": [
        GateDecision("approve", reviewer="po"),  # no answers -> asked again, author not rerun
        GateDecision("approve", reviewer="po", data={"answers": {"OQ-001": "Yes, until approved", "OQ-002": "7 years"}}),
    ]})
    gates = RecordingGates(URSAnswerGuard(reviewer, store), store)
    result = await Scheduler(two_stage_plan(), router, gates, store=store, on_stage_approved=finalize_on_approval(store)).run()

    assert result.status == "completed" and ran == ["req"]
    assert len(reviewer.requests) == 2 and "Approval needs answers for: OQ-001, OQ-002" in reviewer.requests[1].summary
    md = (store.path / "docs" / "urs.md").read_text(encoding="utf-8")
    assert "## Answered questions" in md and "7 years" in md and "## Open questions" not in md
    assert "approved by: po" in (store.path / "memory" / "S2-urs.md").read_text(encoding="utf-8")
    decision = json.loads((store.path / "approvals" / "G-URS-decision-r1.json").read_text(encoding="utf-8"))
    assert decision["data"]["answers"]["OQ-002"] == "7 years"


# ---- through Langflow jobs ----------------------------------------------------------------

async def test_stage_runs_through_langflow_jobs():
    script, _log = scripted()

    def agent(tweaks, text):
        output = script(type("Call", (), {"system": tweaks["system_prompt"], "user": text})())
        return {"agent_id": tweaks["agent_id"], "output": output, "provider": "fake", "model": "m", "cost_usd": 0.02}

    fake = FakeLangflow(agent=agent)
    client = LangflowClient("http://lf", http=httpx.AsyncClient(base_url="http://lf", transport=fake.transport()), poll_s=0.01)
    ids = await install_flows(client)
    outcome = await URSStage(LangflowCaller(client, ids["agentic-task"])).run(URSInput("run-1", NEED), run_id="run-1")
    assert len(outcome.urs["requirements"]) == 3 and outcome.cost_usd == pytest.approx(0.08)
    sent = [s["tweaks"]["agent"] for s in fake.starts]
    assert [t["agent_id"] for t in sent].count("a01-urs-author") == 3 and sent[-1]["agent_id"] == "a02-urs-validator"
    assert all(json.loads(t["output_schema"])["type"] == "object" for t in sent)


def test_check_feedback_quotes_the_statement_because_agents_never_see_the_ids():
    from governance.urs_checks import check_urs

    urs = copy.deepcopy(good_urs())
    nfr = next(r for r in urs["requirements"] if r["type"] == "non_functional")
    nfr["statement"] = "The system shall keep task data safe for users"
    problems = [p for r in check_urs(urs) if r.id == "C09" for p in r.problems]
    assert problems and '"The system shall keep task data safe for users"' in problems[0] and "named standard" in problems[0]


async def test_retry_shows_the_previous_draft_so_feedback_ids_can_be_resolved():
    dupes = {"verdict": "fail", "summary": "Duplicates.", "findings": [
        {"severity": "major", "requirement_ids": ["URS-001", "URS-002"], "issue": "URS-001 and URS-002 overlap", "suggestion": "merge"}]}
    script, log = scripted({"urs-validation": [dupes]})
    outcome = await URSStage(GatewayCaller(gateway_with(script))).run(URSInput("run-1", NEED))
    assert outcome.attempts == 2
    first, second = [u for s, u in log if s == "nfr-elicitation"]
    assert "<previous_draft>" not in first
    assert "<previous_draft>" in second and '"id": "URS-001"' in second and "URS-001 and URS-002 overlap" in second


async def test_each_writer_sees_which_draft_requirements_are_its_own():
    dupes = {"verdict": "fail", "summary": "Duplicates.", "findings": [
        {"severity": "major", "requirement_ids": ["URS-001"], "issue": "overlap", "suggestion": "merge"}]}
    script, log = scripted({"urs-validation": [dupes]})
    await URSStage(GatewayCaller(gateway_with(script))).run(URSInput("run-1", NEED))
    nfr_retry = [u for s, u in log if s == "nfr-elicitation"][1]
    fr_retry = [u for s, u in log if s == "urs-writing"][1]
    nfr_id = next(r["id"] for r in good_urs()["requirements"] if r["type"] == "non_functional")
    assert f'"id": "{nfr_id}"' in nfr_retry and '"written_by": "you"' in nfr_retry and "do not repeat" in nfr_retry
    assert '"written_by": "the other writer: do not repeat"' in fr_retry


def test_merge_drops_a_sentence_written_twice():
    functional = copy.deepcopy(FUNCTIONAL)
    nfr = copy.deepcopy(NFR)
    nfr["requirements"].append({**nfr["requirements"][0], "statement": functional["requirements"][0]["statement"].upper() + " "})
    urs = merge("run-1", SCOPE, functional, nfr)
    assert len(urs["requirements"]) == len(FUNCTIONAL["requirements"]) + len(NFR["requirements"])
    assert [r["id"] for r in urs["requirements"]] == [f"URS-{i:03d}" for i in range(1, len(urs["requirements"]) + 1)]


def test_gui_approval_without_answers_records_the_assumption():
    from platform_core.stages.urs import UNANSWERED, apply_answers

    urs = good_urs()
    first = urs["open_questions"][0]["id"]
    with pytest.raises(ValueError, match="answers missing"):
        apply_answers(urs, {}, "po")
    approved = apply_answers(urs, {first: "Yes"}, "po", allow_unanswered=True)
    by_id = {q["id"]: q for q in approved["resolved_questions"]}
    assert by_id[first]["answer"] == "Yes" and by_id[first]["answered_by"] == "po"
    rest = [q for q in approved["resolved_questions"] if q["id"] != first]
    assert all(q["answer"] == UNANSWERED and "without an answer" in q["answered_by"] for q in rest)
