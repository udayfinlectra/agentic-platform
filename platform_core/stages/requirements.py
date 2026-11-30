"""Stage S3: Requirements (blueprint §7.2).

A3 Requirements Analyst with two skill sub-agents: requirements-analysis on the approved URS, then
acceptance-criteria fanned out over batches of FRs in parallel. Checks R01–R10 (including two-way
traceability) send problems back to the analyst (max_attempts, then E2). Reviewed at G-REQ.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from governance.requirements_checks import build_trace, check_requirements
from governance.urs_checks import failures

from ..gates import GateDecision
from ..runstore import RunStore, sha256_of
from ..scheduler import TaskContext, TaskOutcome
from ..skills import SkillCatalog
from .base import SkillRunner, StageFailed, failed_with  # noqa: F401 - StageFailed is imported from here by callers
from .callers import AgentCaller

ANALYST = "a03-requirements"


class RequirementsStage(SkillRunner):
    def __init__(self, caller: AgentCaller, catalog: SkillCatalog | None = None, max_attempts: int = 2, ac_batch: int = 6):
        super().__init__(caller, catalog)
        self._max_attempts = max_attempts
        self._batch = ac_batch

    async def analyse(self, urs: dict[str, Any], feedback: str | None, run_id: str | None, calls: list[str]):
        user = f"<approved_urs>\n{json.dumps(urs, ensure_ascii=False, indent=1)}\n</approved_urs>"
        if feedback:
            user += f"\n\n<review_feedback>\n{feedback}\n</review_feedback>"
        return await self.run_skill(ANALYST, "requirements-analysis", user, run_id, calls)

    async def acceptance(self, analysis: dict[str, Any], run_id: str | None, calls: list[str]):
        frs = analysis["functional"]
        context = {"entities": [e["name"] for e in analysis["data_entities"]],
                   "api_needs": [{"id": a["id"], "operation": a["operation"]} for a in analysis["api_needs"]]}
        batches = [frs[i:i + self._batch] for i in range(0, len(frs), self._batch)] or [[]]

        async def one(batch):
            user = (f"<functional_requirements>\n{json.dumps(batch, ensure_ascii=False, indent=1)}\n</functional_requirements>\n\n"
                    f"<context>\n{json.dumps(context, ensure_ascii=False)}\n</context>")
            return await self.run_skill(ANALYST, "acceptance-criteria", user, run_id, calls)

        results = await asyncio.gather(*(one(b) for b in batches if b))
        criteria = [c for data, _ in results for c in data["criteria"]]
        return criteria, sum(cost for _, cost in results)

    def assemble(self, work_id: str, urs: dict[str, Any], analysis: dict[str, Any], criteria: list[dict[str, Any]]) -> dict[str, Any]:
        order = {f["id"]: i for i, f in enumerate(analysis["functional"])}
        criteria = sorted(criteria, key=lambda c: order.get(c["fr_id"], len(order)))
        req = {
            "work_id": work_id,
            "urs_sha256": sha256_of(urs),
            "functional": analysis["functional"],
            "non_functional": analysis["non_functional"],
            "acceptance_criteria": [{"id": f"AC-{i:03d}", **c} for i, c in enumerate(criteria, 1)],
            "data_entities": analysis["data_entities"],
            "api_needs": analysis["api_needs"],
            "trace": {},
            "notes": analysis["notes"],
        }
        req["trace"] = build_trace(urs, req)
        return req

    async def run(self, work_id: str, urs: dict[str, Any], feedback: str | None = None, run_id: str | None = None):
        calls: list[str] = []
        cost, problems = 0.0, feedback
        for attempt in range(1, self._max_attempts + 1):
            analysis, c1 = await self.analyse(urs, problems, run_id, calls)
            criteria, c2 = await self.acceptance(analysis, run_id, calls)
            cost += c1 + c2
            req = self.assemble(work_id, urs, analysis, criteria)
            failed = failures(check_requirements(urs, req))
            if not failed:
                return req, attempt, round(cost, 6), calls
            problems = "The automated requirements checks failed:\n- " + "\n- ".join(failed)
        raise failed_with(f"Requirements not accepted after {self._max_attempts} attempts (E2). Last problems:\n{problems}",
                          {"requirements": locals().get("req")}, cost)


def render_markdown(req: dict[str, Any], urs: dict[str, Any]) -> str:
    urs_text = {r["id"]: r["statement"] for r in urs["requirements"]}
    acs: dict[str, list[dict[str, Any]]] = {}
    for a in req["acceptance_criteria"]:
        acs.setdefault(a["fr_id"], []).append(a)
    out = [f"# Requirements: {urs['title']}", "", f"Work item: `{req['work_id']}` · from URS `{req['urs_sha256'][:12]}`", "",
           "## Functional requirements", ""]
    for f in req["functional"]:
        out += [f"### {f['id']} ({f['priority']})", "", f["statement"], "", f"Traces to: {', '.join(f['urs_refs'])}", ""]
        for a in acs.get(f["id"], []):
            out += [f"- **{a['id']} {a['scenario']}**  ", f"  Given {a['given']}  ", f"  When {a['when']}  ", f"  Then {a['then']}"]
        out.append("")
    out += ["## Non-functional requirements", "", "| ID | Category | Requirement | Metric | Traces to | Priority |", "|---|---|---|---|---|---|"]
    out += [f"| {n['id']} | {n['category']} | {n['statement']} | {n['metric']} | {', '.join(n['urs_refs'])} | {n['priority']} |"
            for n in req["non_functional"]]
    out += ["", "## Data entities", ""]
    for e in req["data_entities"]:
        out += [f"**{e['name']}**: {e['description']}", "", "| Attribute | Type | Required | Description |", "|---|---|---|---|"]
        out += [f"| {a['name']} | {a['type']} | {'yes' if a['required'] else 'no'} | {a['description']} |" for a in e["attributes"]]
        out += [*(f"- {r['kind'].replace('_', ' ')} → {r['target']}: {r['description']}" for r in e["relations"]), ""]
    out += ["## API needs", "", "| ID | Operation | Purpose | Inputs | Outputs | For |", "|---|---|---|---|---|---|"]
    out += [f"| {a['id']} | {a['operation']} | {a['purpose']} | {', '.join(a['inputs'])} | {', '.join(a['outputs'])} | {', '.join(a['fr_refs'])} |"
            for a in req["api_needs"]]
    out += ["", "## Traceability (URS → requirements)", "", "| URS | Statement | Covered by |", "|---|---|---|"]
    out += [f"| {uid} | {urs_text.get(uid, '')} | {', '.join(ids)} |" for uid, ids in req["trace"].items()]
    if req["notes"]:
        out += ["", "## Notes for the product owner", "", *(f"- {n}" for n in req["notes"])]
    return "\n".join(out) + "\n"


def requirements_executor(stage: RequirementsStage, store: RunStore):
    async def execute(ctx: TaskContext) -> TaskOutcome:
        urs = store.read_artifact("urs_approved")
        req, attempts, cost, _ = await stage.run(ctx.run_id, urs, feedback=ctx.feedback, run_id=ctx.run_id)
        return TaskOutcome(cost_usd=cost, artifacts={"requirements": req}, summary=(
            f"{len(req['functional'])} FR, {len(req['non_functional'])} NFR, {len(req['acceptance_criteria'])} AC, "
            f"{len(req['data_entities'])} entities, {len(req['api_needs'])} API needs; attempts: {attempts}"))
    return execute


def finalize_on_approval(store: RunStore):
    def finalize(stage: str, decision: GateDecision | None) -> None:
        if stage != "S3" or decision is None:
            return
        req, urs = store.read_artifact("requirements"), store.read_artifact("urs_approved")
        store.write_artifact("requirements_approved", req)
        docs = store.path / "docs"
        docs.mkdir(exist_ok=True)
        (docs / "requirements.md").write_text(render_markdown(req, urs), encoding="utf-8")
        memory = store.path / "memory"
        memory.mkdir(exist_ok=True)
        (memory / "S3-requirements.md").write_text(
            f"# S3 Requirements\n\n- FR: {len(req['functional'])}, NFR: {len(req['non_functional'])}, "
            f"AC: {len(req['acceptance_criteria'])}\n- entities: {', '.join(e['name'] for e in req['data_entities']) or '-'}\n"
            f"- approved by: {decision.reviewer}\n- comment: {decision.comment or '-'}\n", encoding="utf-8")
    return finalize
