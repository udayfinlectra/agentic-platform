"""Stage S2: URS (blueprint §7.1, diagram 08).

A1 URS Author as three skill sub-agents: urs-scope first, then urs-writing ∥ nfr-elicitation.
Deterministic checks C01–C12, then A2 URS Validator. Failed checks or a "fail" verdict go back to
the author with the problems as feedback (max_attempts), then E2. G-URS needs every open question
answered; on approval the answers are folded into the approved URS and urs.md.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Any

from governance.contracts import check_contract
from governance.urs_checks import check_urs, failures

from ..gates import GateDecision, GateRequest, GateService
from ..runstore import RunStore
from ..scheduler import TaskContext, TaskOutcome
from ..skills import SkillCatalog
from .callers import AgentCaller

AUTHOR, VALIDATOR = "a01-urs-author", "a02-urs-validator"


class StageFailed(RuntimeError):
    """Retries used up (E2)."""


@dataclass(frozen=True)
class URSInput:
    work_id: str
    need: str
    context: str = ""


@dataclass
class URSOutcome:
    urs: dict[str, Any]
    report: dict[str, Any]
    attempts: int
    cost_usd: float
    calls: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def merge(work_id: str, scope: dict[str, Any], functional: dict[str, Any], nonfunctional: dict[str, Any]) -> dict[str, Any]:
    """Combine the three sub-agent outputs; number requirements and open questions deterministically."""
    reqs = [dict(r, type="functional", category="feature") for r in functional["requirements"]]
    reqs += [dict(r, type="non_functional") if r.get("type") != "non_functional" else dict(r) for r in nonfunctional["requirements"]]
    for i, r in enumerate(reqs, 1):
        r["id"] = f"URS-{i:03d}"
    questions, seen = [], set()
    for q in [*scope["open_questions"], *functional["open_questions"], *nonfunctional["open_questions"]]:
        key = _norm(q["question"])
        if key and key not in seen:
            seen.add(key)
            questions.append({"id": f"OQ-{len(questions) + 1:03d}", **q})
    assumptions = list(dict.fromkeys([*functional["assumptions"], *nonfunctional["assumptions"]]))
    ordered = [{k: r[k] for k in ("id", "type", "category", "statement", "rationale", "priority", "actor_ids", "acceptance_hint")}
               for r in reqs]
    return {
        "work_id": work_id, "title": scope["title"], "summary": scope["summary"], "actors": scope["actors"],
        "scope": {"in": scope["scope_in"], "out": scope["scope_out"]}, "requirements": ordered,
        "constraints": scope["constraints"], "assumptions": assumptions, "open_questions": questions,
        "glossary": scope["glossary"],
    }


class URSStage:
    def __init__(self, caller: AgentCaller, catalog: SkillCatalog | None = None, max_attempts: int = 2):
        self._caller = caller
        self._catalog = catalog or SkillCatalog()
        self._max_attempts = max_attempts

    async def _skill(self, agent: str, skill: str, user: str, run_id: str | None, calls: list[str]) -> tuple[Any, float]:
        spec = self._catalog.skill(skill)
        result = await self._caller.call(agent, self._catalog.system_prompt(agent, skill), user, spec.schema(), run_id)
        check = check_contract(spec.output_contract, result.data)
        if not check.ok:
            raise ValueError(f"{skill} output breaks {spec.output_contract}: {'; '.join(check.errors[:3])}")
        calls.append(f"{agent}/{skill}@{spec.version} via {result.provider}/{result.model}")
        return result.data, result.cost_usd

    async def author(self, inp: URSInput, feedback: str | None, run_id: str | None, calls: list[str]) -> tuple[dict, float]:
        base = f"<need>\n{inp.need}\n</need>"
        if inp.context:
            base += f"\n\n<context>\n{inp.context}\n</context>"
        if feedback:
            base += f"\n\n<review_feedback>\n{feedback}\n</review_feedback>"
        scope, c1 = await self._skill(AUTHOR, "urs-scope", base, run_id, calls)
        with_scope = f"{base}\n\n<agreed_scope>\n{json.dumps(scope, ensure_ascii=False, indent=1)}\n</agreed_scope>"
        (functional, c2), (nonfunctional, c3) = await asyncio.gather(
            self._skill(AUTHOR, "urs-writing", with_scope, run_id, calls),
            self._skill(AUTHOR, "nfr-elicitation", with_scope, run_id, calls),
        )
        return merge(inp.work_id, scope, functional, nonfunctional), c1 + c2 + c3

    async def validate(self, urs: dict[str, Any], run_id: str | None, calls: list[str]) -> tuple[dict, float]:
        user = f"<draft_urs>\n{json.dumps(urs, ensure_ascii=False, indent=1)}\n</draft_urs>"
        return await self._skill(VALIDATOR, "urs-validation", user, run_id, calls)

    async def run(self, inp: URSInput, feedback: str | None = None, run_id: str | None = None) -> URSOutcome:
        calls: list[str] = []
        cost, problems = 0.0, feedback
        for attempt in range(1, self._max_attempts + 1):
            urs, c = await self.author(inp, problems, run_id, calls)
            cost += c
            failed = failures(check_urs(urs))
            if failed:
                problems = "The automated URS checks failed:\n- " + "\n- ".join(failed)
                continue
            report, c = await self.validate(urs, run_id, calls)
            cost += c
            if report["verdict"] == "fail":
                problems = "The URS validator rejected the draft:\n- " + "\n- ".join(
                    f"[{f['severity']}] {', '.join(f['requirement_ids']) or 'general'}: {f['issue']} -> {f['suggestion']}"
                    for f in report["findings"])
                continue
            return URSOutcome(urs, report, attempt, round(cost, 6), calls)
        raise StageFailed(f"URS not accepted after {self._max_attempts} attempts (E2). Last problems:\n{problems}")


# -- Markdown -------------------------------------------------------------------------------

def render_markdown(urs: dict[str, Any], report: dict[str, Any] | None = None) -> str:
    actors = {a["id"]: a["name"] for a in urs["actors"]}
    out = [f"# URS: {urs['title']}", "", f"Work item: `{urs['work_id']}`", "", urs["summary"], "", "## Actors", "",
           "| ID | Name | Description |", "|---|---|---|"]
    out += [f"| {a['id']} | {a['name']} | {a['description']} |" for a in urs["actors"]]
    out += ["", "## Scope", "", "**In scope**", "", *(f"- {s}" for s in urs["scope"]["in"]), "", "**Out of scope**", "",
            *(f"- {s}" for s in urs["scope"]["out"] or ["(none stated)"])]
    for kind, heading in (("functional", "Functional requirements"), ("non_functional", "Non-functional requirements")):
        rows = [r for r in urs["requirements"] if r["type"] == kind]
        out += ["", f"## {heading}", "", "| ID | Requirement | Priority | Actors | Category | How to verify |", "|---|---|---|---|---|---|"]
        out += [f"| {r['id']} | {r['statement']}<br/><small>Why: {r['rationale']}</small> | {r['priority']} | "
                f"{', '.join(actors.get(a, a) for a in r['actor_ids']) or '-'} | {r['category']} | {r['acceptance_hint']} |" for r in rows]
    if urs["constraints"]:
        out += ["", "## Constraints", "", *(f"- {c}" for c in urs["constraints"])]
    if urs["assumptions"]:
        out += ["", "## Assumptions (confirm at G-URS)", "", *(f"- {a}" for a in urs["assumptions"])]
    if urs["open_questions"]:
        out += ["", "## Open questions (answer at G-URS)", "", "| ID | Question | Why it matters |", "|---|---|---|"]
        out += [f"| {q['id']} | {q['question']} | {q['why_it_matters']} |" for q in urs["open_questions"]]
    if urs.get("resolved_questions"):
        out += ["", "## Answered questions", "", "| ID | Question | Answer | By |", "|---|---|---|---|"]
        out += [f"| {q['id']} | {q['question']} | {q['answer']} | {q['answered_by']} |" for q in urs["resolved_questions"]]
    if urs["glossary"]:
        out += ["", "## Glossary", "", *(f"- **{g['term']}**: {g['definition']}" for g in urs["glossary"])]
    if report:
        out += ["", "## Validator review", "", f"Verdict: **{report['verdict']}**. {report['summary']}"]
        out += [f"- [{f['severity']}] {', '.join(f['requirement_ids']) or 'general'}: {f['issue']} (suggestion: {f['suggestion']})"
                for f in report["findings"]]
    return "\n".join(out) + "\n"


# -- G-URS: answers required, then finalize ----------------------------------------------------

def missing_answers(urs: dict[str, Any], answers: dict[str, str]) -> list[str]:
    return [q["id"] for q in urs["open_questions"] if not str(answers.get(q["id"], "")).strip()]


def apply_answers(urs: dict[str, Any], answers: dict[str, str], answered_by: str) -> dict[str, Any]:
    missing = missing_answers(urs, answers)
    if missing:
        raise ValueError(f"answers missing for {', '.join(missing)}")
    approved = json.loads(json.dumps(urs))
    approved["resolved_questions"] = [{"id": q["id"], "question": q["question"], "answer": answers[q["id"]].strip(),
                                       "answered_by": answered_by} for q in urs["open_questions"]]
    approved["open_questions"] = []
    return approved


class URSAnswerGuard:
    """Wraps a GateService: a G-URS approval without answers to every open question is asked again
    (without rerunning the author). After max_asks it becomes request_changes."""

    def __init__(self, inner: GateService, store: RunStore, gate: str = "G-URS", max_asks: int = 3):
        self._inner, self._store, self._gate, self._max_asks = inner, store, gate, max_asks

    async def request(self, req: GateRequest) -> GateDecision:
        if req.gate != self._gate:
            return await self._inner.request(req)
        urs = self._store.read_artifact("urs")
        ids = [q["id"] for q in urs["open_questions"]]
        current = req
        if ids:
            current = GateRequest(req.gate, req.stage, req.round, req.summary + f"\nAnswer every open question to approve: {', '.join(ids)}",
                                  req.artifacts, req.allowed, {**req.data, "open_questions": ids})
        for _ in range(self._max_asks):
            decision = await self._inner.request(current)
            if decision.decision != "approve":
                return decision
            missing = missing_answers(urs, decision.data.get("answers", {}))
            if not missing:
                return decision
            current = GateRequest(req.gate, req.stage, req.round, req.summary + f"\nApproval needs answers for: {', '.join(missing)}",
                                  req.artifacts, req.allowed, {**req.data, "missing_answers": missing})
        return GateDecision("request_changes", reviewer=decision.reviewer,
                            comment=f"Approved without answers for {', '.join(missing)}; please clarify in the URS.")


# -- Scheduler wiring --------------------------------------------------------------------------

def urs_executor(stage: URSStage, need: str, context: str = ""):
    async def execute(ctx: TaskContext) -> TaskOutcome:
        outcome = await stage.run(URSInput(ctx.run_id, need, context), feedback=ctx.feedback, run_id=ctx.run_id)
        questions = len(outcome.urs["open_questions"])
        return TaskOutcome(
            cost_usd=outcome.cost_usd,
            artifacts={"urs": outcome.urs, "urs_validation": outcome.report},
            summary=(f"{len(outcome.urs['requirements'])} requirements, {questions} open question(s), "
                     f"validator: {outcome.report['verdict']}, attempts: {outcome.attempts}"),
        )
    return execute


def finalize_on_approval(store: RunStore):
    """Scheduler on_stage_approved hook for S2: write urs_approved, urs.md and a memory record."""
    def finalize(stage: str, decision: GateDecision | None) -> None:
        if stage != "S2" or decision is None:
            return
        urs = store.read_artifact("urs")
        approved = apply_answers(urs, decision.data.get("answers", {}), decision.reviewer)
        store.write_artifact("urs_approved", approved)
        report = store.read_artifact("urs_validation")
        docs = store.path / "docs"
        docs.mkdir(exist_ok=True)
        (docs / "urs.md").write_text(render_markdown(approved, report), encoding="utf-8")
        memory = store.path / "memory"
        memory.mkdir(exist_ok=True)
        (memory / "S2-urs.md").write_text(
            f"# S2 URS\n\n- requirements: {len(approved['requirements'])}\n- answered questions: {len(approved['resolved_questions'])}\n"
            f"- validator verdict: {report['verdict']}\n- approved by: {decision.reviewer}\n- comment: {decision.comment or '-'}\n",
            encoding="utf-8")
    return finalize
