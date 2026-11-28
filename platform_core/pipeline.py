"""Design phase: S1 Intake -> S2 URS -> S3 Requirements -> S4 Architecture -> S5 Plan, one scheduler run, five gates.

The approved build plan (run_plan_approved) is the input of the build phase (S6–S10). For an enhancement (W2) of a repo
whose project memory holds the current architecture, the architect changes that architecture and the plan builds only the
affected components.

    python -m platform_core.pipeline --need "Employees request leave ..." --run-id run-0001 [--repo D:/GIT/leave-app]
        [--work-type enhancement] [--gates inbox]
        (uses the configured LLM vendor; asks you at each gate in the terminal, or in the Approval Inbox)
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from governance.git_naming import GitRules, topic_branch

from . import overrides
from .gates import GateDecision, GateRequest, GateService, RecordingGates
from .llm import default_gateway
from .runstore import RunStore
from .scheduler import RunPlan, RunResult, Scheduler
from .skills import reset_overlay, use_overlay
from .stages import architecture, plan, requirements, urs
from .stages import intake as intake_mod
from .stages.base import chain_hooks
from .stages.callers import AgentCaller, GatewayCaller

INTAKE_STAGE = ("S1", "Intake", "G-INTAKE", "intake", "a11-intake")
DESIGN_STAGES = [("S2", "URS", "G-URS", "urs", "a01-urs-author"), ("S3", "Requirements", "G-REQ", "requirements", "a03-requirements"),
                 ("S3b", "Stack & skills", "G-STACK", "stack", "platform"),
                 ("S4", "Architecture", "G-ARCH", "architecture", "a18-architect"), ("S5", "Plan", "G-PLAN", "plan", "a00-planner")]


def design_plan(run_id: str, work_type: str, topic: str, budget_usd: float, intake: bool = False) -> RunPlan:
    tasks, prev = [], None
    stages = [INTAKE_STAGE, *DESIGN_STAGES] if intake else DESIGN_STAGES
    for stage, _title, _gate, task_id, agent in stages:
        tasks.append({"id": task_id, "stage": stage, "agent_id": agent, "depends_on": [prev] if prev else []})
        prev = task_id
    return RunPlan.from_dict({"run_id": run_id, "work_type": work_type, "topic_branch": topic, "budget_usd": budget_usd,
                              "stages": [{"name": s, "title": t, "gate": g} for s, t, g, _, _ in stages], "tasks": tasks})


async def run_design_phase(need: str, caller: AgentCaller, reviewer: GateService, store: RunStore, *,
                           build_budget: float = 10.0, design_budget: float = 5.0, context: str = "",
                           repo: str | Path | None = None, intake: bool = False) -> RunResult:
    """intake=True adds S1 (A11/A13, G-INTAKE) before the URS; its approved context feeds the URS."""
    state = store.load_state()
    url_stage = urs.URSStage(caller)

    async def urs_with_context(ctx):
        text = context
        if (store.path / "artifacts" / "intake_approved.json").exists():
            text = "\n\n".join(t for t in (context, intake_mod.context_text(store.read_artifact("intake_approved"))) if t)
        return await urs.urs_executor(url_stage, need, text)(ctx)

    executors = {
        "S1": intake_mod.intake_executor(intake_mod.IntakeStage(caller), store, need, repo, hint=state.get("work_type", "")),
        "S2": urs_with_context,
        "S3": requirements.requirements_executor(requirements.RequirementsStage(caller), store),
        "S3b": overrides.stack_executor(store),
        "S4": architecture.architecture_executor(architecture.ArchitectureStage(caller), store),
        "S5": plan.plan_executor(plan.PlanStage(caller), store, budget=build_budget),
    }

    async def router(ctx):
        return await executors[ctx.task.stage](ctx)

    gates = RecordingGates(urs.URSAnswerGuard(architecture.IntegrationApprovalGuard(reviewer, store), store), store)
    hooks = chain_hooks(intake_mod.finalize_on_approval(store), urs.finalize_on_approval(store), requirements.finalize_on_approval(store),
                        overrides.finalize_on_approval(store), architecture.finalize_on_approval(store), plan.finalize_on_approval(store))
    run_plan = design_plan(store.run_id, state.get("work_type", "new_development"), state.get("topic_branch", "feature/initial-setup"),
                           design_budget, intake=intake)
    token = use_overlay(store.path / "overrides")  # the run's Stack & skills edits (G-STACK) apply to every later stage
    try:
        return await Scheduler(run_plan, router, gates, store=store, on_stage_approved=hooks, max_parallel=1).run()
    finally:
        reset_overlay(token)


def build_plan(store: RunStore) -> RunPlan:
    return RunPlan.from_dict(store.read_artifact("run_plan_approved"))


class ConsoleGates:
    """Asks the person at the terminal (for trying the pipeline locally)."""

    def __init__(self, store: RunStore, reviewer: str = "console"):
        self._store, self._reviewer = store, reviewer

    async def request(self, req: GateRequest) -> GateDecision:
        return await asyncio.to_thread(self._ask, req)

    def _ask(self, req: GateRequest) -> GateDecision:
        print(f"\n=== {req.gate} (round {req.round}) ===\n{req.summary}")
        for name in req.artifacts:
            print(f"  artifact: {self._store.path / 'artifacts' / (name + '.json')}")
        if req.gate == "G-STACK":
            print(f"Review and edit the stack and skills: http://127.0.0.1:7870/skills?run={self._store.run_id} "
                  "(start the Approval Inbox with python -m platform_core.inbox)")
        choice = ""
        while choice not in req.allowed:
            choice = input(f"Decision {list(req.allowed)}: ").strip()
        comment = input("Comment (optional): ").strip()
        data: dict = {}
        if choice == "approve" and req.data.get("open_questions"):
            data["answers"] = {q: input(f"Answer for {q}: ").strip() for q in req.data["open_questions"]}
        if choice == "approve" and req.gate == "G-PLAN":
            raised = input("New build budget in USD (Enter to keep): ").strip()
            if raised:
                data["budget_usd"] = float(raised)
        if choice == "approve" and req.gate == "G-DELIVERY":
            while data.get("scope") not in ("both", "infra", "cicd", "skip"):
                data["scope"] = input("Scope [both/infra/cicd/skip]: ").strip()
            default = req.data.get("default_target", "local")
            target = input(f"Deployment target [local/cloud] (Enter = {default}): ").strip()
            if target:
                data["target"] = target
        if choice == "approve" and req.data.get("integrations"):
            data["providers"] = {cid: {f: input(f"{cid} {f}: ").strip() for f in ("provider", "data_shared", "cost")}
                                 for cid in req.data["integrations"]}
        if choice == "accept" and req.gate == "E6":
            while not comment:
                comment = input("Reason for accepting the destructive change (required): ").strip()
        if choice == "approve" and req.gate == "G-INTAKE":
            corrected = input("Correct the work type (Enter to keep): ").strip()
            if corrected:
                data["work_type"] = corrected
            name = input("Correct the branch name (Enter to keep): ").strip()
            if name:
                data["name"] = name
        if choice == "approve" and req.data.get("waivable") and req.gate == "G-REVIEW":
            raw = input('Waivers as JSON, e.g. {"F-003": "reason"} (Enter for none): ').strip()
            if raw:
                data["waivers"] = json.loads(raw)
        if choice == "raise_budget":
            data["amount"] = float(input("Add how many USD? ").strip() or 0)
        return GateDecision(choice, reviewer=self._reviewer, comment=comment, data=data)


async def _main(args: argparse.Namespace) -> None:
    from .phases import reviewer_for, wrap_reviewer

    rules = GitRules.load()
    topic = topic_branch(rules, args.work_type, args.name or args.need)
    store = RunStore.create(args.runs, args.run_id, need=args.need, work_type=args.work_type, topic_branch=topic)
    reviewer = wrap_reviewer(reviewer_for(args.gates, store), store)
    result = await run_design_phase(args.need, GatewayCaller(default_gateway()), reviewer, store,
                                    build_budget=args.build_budget, repo=args.repo or None, intake=not args.no_intake)
    print(json.dumps({"status": result.status, "reason": result.reason, "spent_usd": result.spent_usd}, indent=2))
    if result.status == "completed":
        print(f"Build plan: {store.path / 'docs' / 'plan.md'}")


def main() -> None:
    from .envfile import load_env

    load_env()
    parser = argparse.ArgumentParser(description="Run the design phase (S1 Intake, S2-S5) with gates in the terminal or the Approval Inbox")
    parser.add_argument("--need", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--work-type", default="new_development")
    parser.add_argument("--name", default="")
    parser.add_argument("--runs", default=str(Path("runs")))
    parser.add_argument("--build-budget", type=float, default=10.0)
    parser.add_argument("--repo", default="", help="target repository to inspect at S1 Intake (existing product for enhancements)")
    parser.add_argument("--gates", choices=["console", "inbox"], default="console")
    parser.add_argument("--no-intake", action="store_true", help="skip S1 Intake (design straight from the need)")
    asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    main()
