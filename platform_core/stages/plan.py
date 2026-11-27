"""Stage S5: Plan (blueprint §7.4, diagram 10).

derive_skeleton(): deterministic task DAG for the build phase from the approved architecture
  - S6 UX (a04-ux) and S9 UI (a07-ui) per frontend component; S9 depends on its S6 task
  - S7 Backend (a05-backend) per backend component; S8 Middleware (a06-middleware) per middleware
    component, depending on every S7 task (blueprint §8)
  - S10 Test authoring (a09-test) per backend/frontend component
  - file scope = the component's module path (A05 guarantees no overlap); tests get tests/<component>/
A0 (skill task-dag-planning) adds description, skills subset and budget per task; checks P01–P08; G-PLAN.
"""

from __future__ import annotations

import json
import re
from typing import Any

from governance.contracts import check_contract
from governance.urs_checks import CheckResult, failures

from ..gates import GateDecision
from ..runstore import RunStore, sha256_of
from ..scheduler import PlanError, RunPlan, TaskContext, TaskOutcome
from ..skills import SkillCatalog
from .base import SkillRunner, StageFailed
from .callers import AgentCaller

PLANNER = "a00-planner"
BUILD_STAGES = {
    "S6": {"title": "UX", "gate": "G-UX", "agent": "a04-ux", "skills": ["ux-spec", "wireframing"]},
    "S7": {"title": "Backend", "gate": "G-BE", "agent": "a05-backend", "skills": ["sqlalchemy-models", "fastapi-backend", "db-migrations"]},
    "S7c": {"title": "Integration", "gate": "G-INTB", "agent": "a19-integration",
            "skills": ["client-from-spec", "adapter", "webhooks", "contract-tests"]},
    "S8": {"title": "Middleware", "gate": "G-MW", "agent": "a06-middleware", "skills": ["middleware-security", "error-handling"]},
    "S9": {"title": "UI", "gate": "G-UI", "agent": "a07-ui", "skills": ["frontend-ui", "api-client"]},
    "S10": {"title": "Test authoring", "gate": "G-TESTS", "agent": "a09-test", "skills": ["test-authoring"]},
}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def derive_skeleton(arch: dict[str, Any], only: set[str] | None = None) -> list[dict[str, Any]]:
    """`only`: component ids to build (W2 enhancement delta); None builds every component."""
    tasks: list[dict[str, Any]] = []
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for comp in arch["components"]:
        if only is not None and comp["id"] not in only:
            continue
        by_kind.setdefault(comp["kind"], []).append(comp)

    def add(stage, comp, prefix, scope, deps=()):
        tasks.append({"id": f"{prefix}-{comp['id'].lower()}", "stage": stage, "agent_id": BUILD_STAGES[stage]["agent"],
                      "component_id": comp["id"], "file_scope": scope, "depends_on": list(deps),
                      "allowed_skills": BUILD_STAGES[stage]["skills"]})

    for comp in by_kind.get("backend", []):
        add("S7", comp, "be", [comp["module_path"] + "**"])
    for comp in by_kind.get("integration", []):  # S7c runs in parallel with S7 (blueprint §8.1)
        add("S7c", comp, "int", [comp["module_path"] + "**", f"tests/{_slug(comp['name'])}-contract/**"])
    backend_ids = [t["id"] for t in tasks if t["stage"] == "S7"]
    for comp in by_kind.get("middleware", []):
        add("S8", comp, "mw", [comp["module_path"] + "**"], backend_ids)
    for comp in by_kind.get("frontend", []):
        add("S6", comp, "ux", [f"docs/ux/{_slug(comp['name'])}/**"])
        add("S9", comp, "ui", [comp["module_path"] + "**"], [f"ux-{comp['id'].lower()}"])
    # every component that carries code gets a test task (middleware too: threats often live there)
    for comp in [*by_kind.get("backend", []), *by_kind.get("integration", []), *by_kind.get("middleware", []),
                 *by_kind.get("frontend", [])]:
        add("S10", comp, "test", [f"tests/{_slug(comp['name'])}/**"])
    return tasks


def _scope_root(glob: str) -> str:
    return glob.removesuffix("**").rstrip("/") + "/"


def check_plan(arch: dict[str, Any], req: dict[str, Any], plan: dict[str, Any], skeleton: list[dict[str, Any]],
               refinement: dict[str, Any]) -> list[CheckResult]:
    """P01–P08."""
    results: list[CheckResult] = []

    def add(cid: str, name: str, problems: list[str]) -> None:
        results.append(CheckResult(cid, name, not problems, tuple(problems)))

    contract = check_contract("run_plan", plan)
    problems = list(contract.errors)
    if contract.ok:
        try:
            RunPlan.from_dict(plan)
        except PlanError as exc:
            problems.append(str(exc))
    add("P01", "contract and DAG", problems)

    skeleton_ids = [t["id"] for t in skeleton]
    returned = [t["task_id"] for t in refinement["tasks"]]
    problems = [f"task {t} is missing from the planner output" for t in skeleton_ids if t not in returned]
    problems += [f"task {t} is not in the skeleton (tasks cannot be added)" for t in returned if t not in skeleton_ids]
    problems += [f"task {t} appears more than once" for t in sorted({t for t in returned if returned.count(t) > 1})]
    add("P02", "tasks unchanged", problems)

    allowed = {t["id"]: set(t["allowed_skills"]) for t in skeleton}
    problems = []
    for t in refinement["tasks"]:
        if t["task_id"] in allowed:
            if not t["skills"]:
                problems.append(f"{t['task_id']} has no skills")
            problems += [f"{t['task_id']} uses skill {s!r} not allowed for its stage" for s in t["skills"] if s not in allowed[t["task_id"]]]
    add("P03", "skills", problems)

    budgets = [t["budget_usd"] for t in refinement["tasks"]]
    problems = [f"{t['task_id']} has a non-positive budget" for t in refinement["tasks"] if t["budget_usd"] <= 0]
    if sum(budgets) > plan["budget_usd"] + 1e-9:
        problems.append(f"task budgets add up to ${sum(budgets):.2f}, above the run budget ${plan['budget_usd']:.2f}")
    add("P04", "budget", problems)

    comps = {c["id"]: c for c in arch["components"]}
    tasks = {t["id"]: t for t in plan["tasks"]}
    build_frs = {f for t in plan["tasks"] if t["stage"] in ("S7", "S7c", "S9") for f in comps[t["id"].split("-", 1)[1].upper()]["fr_refs"]}
    test_frs = {f for t in plan["tasks"] if t["stage"] == "S10" for f in comps[t["id"].split("-", 1)[1].upper()]["fr_refs"]}
    fr_ids = [f["id"] for f in req["functional"]]
    add("P05", "FR coverage", [f"{f} has no build task" for f in fr_ids if f not in build_frs]
        + [f"{f} has no test task" for f in fr_ids if f not in test_frs])

    roots = sorted((_scope_root(g), tid) for tid, t in tasks.items() for g in t.get("file_scope", []))
    problems = []
    for i, (a, ta) in enumerate(roots):
        for b, tb in roots[i + 1:]:
            if ta != tb and b.startswith(a):
                problems.append(f"file scope of {tb} ({b}) overlaps {ta} ({a})")
    add("P06", "file scopes", problems)

    problems = []
    for tid, t in tasks.items():
        comp = comps.get(tid.split("-", 1)[1].upper())
        if t["stage"] in ("S7", "S8", "S9") and comp and not all(_scope_root(g).startswith(comp["module_path"])
                                                                for g in t["file_scope"]):
            problems.append(f"{tid} file scope is outside its component path {comp['module_path']}")
        if t["agent_id"] != BUILD_STAGES[t["stage"]]["agent"]:
            problems.append(f"{tid} uses agent {t['agent_id']} but {t['stage']} needs {BUILD_STAGES[t['stage']]['agent']}")
    add("P07", "stage agents and scopes", problems)

    add("P08", "gates", [f"stage {s['name']} must use gate {BUILD_STAGES[s['name']]['gate']}" for s in plan["stages"]
                         if s["gate"] != BUILD_STAGES.get(s["name"], {}).get("gate")])

    tested = {t["id"].split("-", 1)[1].upper() for t in plan["tasks"] if t["stage"] == "S10"}
    add("P09", "threat tests", [f"{t['id']} ({t['test_id']}) has no component with a test task" for t in arch.get("threats", [])
                                if not set(t["component_ids"]) & tested])
    return results


class PlanStage(SkillRunner):
    def __init__(self, caller: AgentCaller, catalog: SkillCatalog | None = None, max_attempts: int = 2):
        super().__init__(caller, catalog)
        self._max_attempts = max_attempts

    def assemble(self, run_id: str, work_type: str, topic: str, budget: float, skeleton, refinement) -> dict[str, Any]:
        refined = {t["task_id"]: t for t in refinement["tasks"]}
        stages = [s for s in BUILD_STAGES if any(t["stage"] == s for t in skeleton)]
        return {
            "run_id": f"{run_id}-build", "work_type": work_type, "topic_branch": topic, "budget_usd": budget,
            "stages": [{"name": s, "title": BUILD_STAGES[s]["title"], "gate": BUILD_STAGES[s]["gate"]} for s in stages],
            "tasks": [{"id": t["id"], "stage": t["stage"], "agent_id": t["agent_id"], "depends_on": t["depends_on"],
                       "file_scope": t["file_scope"], "budget_usd": float(refined.get(t["id"], {}).get("budget_usd", 0.0)),
                       "skills": list(refined.get(t["id"], {}).get("skills", []))} for t in skeleton],
        }

    async def run(self, arch, req, *, run_id: str, work_type: str, topic: str, budget: float,
                  feedback: str | None = None, only: set[str] | None = None) -> tuple[dict[str, Any], dict[str, Any], int, float, list[str]]:
        skeleton = derive_skeleton(arch, only)
        if not skeleton:
            raise StageFailed("no component is affected by this change (W2 'no change'); reject at G-ARCH or revise the requirements"
                              if only is not None else "the architecture has no buildable components")
        calls: list[str] = []
        cost, problems = 0.0, feedback
        for attempt in range(1, self._max_attempts + 1):
            user = (f"<run_budget_usd>{budget}</run_budget_usd>\n\n<task_skeleton>\n{json.dumps(skeleton, indent=1)}\n</task_skeleton>\n\n"
                    f"<architecture>\n{json.dumps({k: arch[k] for k in ('components', 'endpoints', 'data_model')}, ensure_ascii=False)}\n"
                    f"</architecture>\n\n<requirements>\n{json.dumps({k: req[k] for k in ('functional', 'non_functional')}, ensure_ascii=False)}\n"
                    f"</requirements>")
            if problems:
                user += f"\n\n<review_feedback>\n{problems}\n</review_feedback>"
            refinement, c = await self.run_skill(PLANNER, "task-dag-planning", user, run_id, calls)
            cost += c
            plan = self.assemble(run_id, work_type, topic, budget, skeleton, refinement)
            failed = failures(check_plan(arch, req, plan, skeleton, refinement))
            if not failed:
                meta = {"architecture_sha256": sha256_of(arch), "descriptions": {t["task_id"]: t["description"] for t in refinement["tasks"]},
                        "risks": refinement["risks"], "assumptions": refinement["assumptions"]}
                return plan, meta, attempt, round(cost, 6), calls
            problems = "The automated plan checks failed:\n- " + "\n- ".join(failed)
        raise StageFailed(f"Plan not accepted after {self._max_attempts} attempts (E2). Last problems:\n{problems}")


def render_markdown(plan: dict[str, Any], meta: dict[str, Any]) -> str:
    def node(tid: str) -> str:
        return tid.replace("-", "_")

    out = [f"# Build plan `{plan['run_id']}`", "", (f"Topic branch `{plan['topic_branch']}` · budget ${plan['budget_usd']:.2f} · "
           f"planned ${sum(t['budget_usd'] for t in plan['tasks']):.2f}"), "", "```mermaid", "flowchart LR"]
    for stage in plan["stages"]:
        out.append(f'    subgraph {stage["name"]}["{stage["name"]} {stage["title"]} · {stage["gate"]}"]')
        out += [f'        {node(t["id"])}["{t["id"]}"]' for t in plan["tasks"] if t["stage"] == stage["name"]]
        out.append("    end")
    out += [f"    {node(d)} --> {node(t['id'])}" for t in plan["tasks"] for d in t["depends_on"]]
    out += ["```", "", "| Task | Stage | Agent | Skills (sub-agents) | File scope | Budget | What |", "|---|---|---|---|---|---|---|"]
    out += [f"| {t['id']} | {t['stage']} | {t['agent_id']} | {', '.join(t['skills'])} | `{', '.join(t['file_scope'])}` | "
            f"${t['budget_usd']:.2f} | {meta['descriptions'].get(t['id'], '')} |" for t in plan["tasks"]]
    out += ["", "## Risks", "", *(f"- {r}" for r in meta["risks"]), "", "## Assumptions (confirm at G-PLAN)", "",
            *(f"- {a}" for a in meta["assumptions"])]
    return "\n".join(out) + "\n"


def plan_executor(stage: PlanStage, store: RunStore, budget: float):
    async def execute(ctx: TaskContext) -> TaskOutcome:
        state = store.load_state()
        only = None
        if state.get("work_type") == "enhancement" and (store.path / "artifacts" / "architecture_delta.json").exists():
            only = set(store.read_artifact("architecture_delta")["affected_components"])
        plan, meta, attempts, cost, _ = await stage.run(
            store.read_artifact("architecture_approved"), store.read_artifact("requirements_approved"),
            run_id=ctx.run_id, work_type=state.get("work_type", "new_development"),
            topic=state.get("topic_branch", "feature/initial-setup"), budget=budget, feedback=ctx.feedback, only=only)
        return TaskOutcome(cost_usd=cost, artifacts={"run_plan": plan, "plan_meta": meta}, summary=(
            f"{len(plan['tasks'])} build tasks in {len(plan['stages'])} stages, planned "
            f"${sum(t['budget_usd'] for t in plan['tasks']):.2f} of ${plan['budget_usd']:.2f}; attempts: {attempts}"))
    return execute


def finalize_on_approval(store: RunStore):
    """G-PLAN: decision.data may raise the build budget ("budget_usd"); writes run_plan_approved, plan.md, memory."""
    def finalize(stage: str, decision: GateDecision | None) -> None:
        if stage != "S5" or decision is None:
            return
        plan, meta = store.read_artifact("run_plan"), store.read_artifact("plan_meta")
        if decision.data.get("budget_usd"):
            plan = {**plan, "budget_usd": float(decision.data["budget_usd"])}
        RunPlan.from_dict(plan)  # must still be a valid DAG
        store.write_artifact("run_plan_approved", plan)
        docs = store.path / "docs"
        docs.mkdir(exist_ok=True)
        (docs / "plan.md").write_text(render_markdown(plan, meta), encoding="utf-8")
        memory = store.path / "memory"
        memory.mkdir(exist_ok=True)
        (memory / "S5-plan.md").write_text(
            f"# S5 Plan\n\n- build tasks: {len(plan['tasks'])}\n- budget: ${plan['budget_usd']:.2f}\n- approved by: {decision.reviewer}\n"
            f"- comment: {decision.comment or '-'}\n", encoding="utf-8")
    return finalize
