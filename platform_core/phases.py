"""Run the phases after design from the terminal, on the run store the design phase filled.

    python -m platform_core.phases build   --run-id run-0001 --repo D:/GIT/leave-app
    python -m platform_core.phases deliver --run-id run-0001 --repo D:/GIT/leave-app [--push]
    python -m platform_core.phases release --run-id run-0001 --repo D:/GIT/leave-app [--push]
    python -m platform_core.phases fix     --run-id fix-0001 --repo D:/GIT/leave-app --bug "Balance goes negative ..." [--hot]

build    S6–S10 from the approved plan (run_plan_approved); creates the repo (A12) for new development when it is missing
deliver  S11–S15 on the integrated topic branch (rebased and re-tested when development moved); a send back to Build at
         G-REVIEW or G-TESTRUN reruns the named build tasks (their gates are asked again), then Deliver starts over
release  S16–S19 after the topic branch is merged into development
fix      W3 bug fix / W4 hot fix (--hot): S1 Intake, S2b Bug investigation, S7b Scoped fix; then run `deliver` on the same run id

Gates are asked in the terminal (--gates console, default) or in the Approval Inbox (--gates inbox; start it with
`python -m platform_core.inbox`). After each phase A15 commits the project memory (.agentic/memory/) on the topic branch.
Nothing is pushed unless --push is given (and the repo has an `origin` remote).
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

import yaml

from governance.git_naming import GitRules, task_branch

from .gates import GateService, RecordingGates
from .memory import MemoryGates, MemoryKeeper
from .run_control import stop_requested_for
from .runstore import RunStore
from .scheduler import RunPlan, RunResult, Scheduler
from .settings import Orchestration, PolicyGates, SubagentPolicy
from .stages.base import chain_hooks
from .stages.build import BuildStage, build_executor, integrate_on_approval
from .stages.callers import AgentCaller
from .workspace import Workspace

GIT_CONFIG = Path(__file__).resolve().parents[1] / "config" / "git.yaml"


def worktree_root_default(repo: str | Path) -> Path:
    return Path(yaml.safe_load(GIT_CONFIG.read_text(encoding="utf-8")).get("worktree_root") or Path(repo).parent / ".worktrees")


def workspace_for(store: RunStore, repo: str | Path, rules: GitRules | None = None, worktree_root: str | Path | None = None) -> Workspace:
    """The target repo for a run: created with main/development/topic for new development (for the run's repository layout),
    else the topic is ensured."""
    from .layout import run_layout

    rules = rules or GitRules.load()
    state = store.load_state()
    topic = state.get("topic_branch") or "feature/initial-setup"
    ws = Workspace(repo, worktree_root or worktree_root_default(repo), topic, rules)
    if not (Path(repo) / ".git").exists():
        if state.get("work_type", "new_development") != "new_development":
            raise FileNotFoundError(f"{repo} is not a git repository; only new development creates one")
        urs = store.read_artifact("urs_approved") if (store.path / "artifacts" / "urs_approved.json").exists() else {}
        ws.init_new(urs.get("title") or Path(repo).name, layout=run_layout(store))
    else:
        ws.ensure_topic()
    return ws


def wrap_reviewer(reviewer: GateService, store: RunStore) -> GateService:
    """Every phase: gates.yaml policy next to the person, every decision recorded for the Memory Keeper."""
    return MemoryGates(PolicyGates(reviewer), MemoryKeeper(store))


async def run_build_phase(store: RunStore, ws: Workspace, caller: AgentCaller, reviewer: GateService, max_parallel: int = 4,
                          scheduler_kwargs: dict[str, Any] | None = None, subagents: SubagentPolicy | None = None) -> RunResult:
    plan = RunPlan.from_dict(store.read_artifact("run_plan_approved"))
    stage = BuildStage(caller, store, ws, subagents=subagents)
    kwargs = {"max_parallel": max_parallel, **(scheduler_kwargs or {})}
    return await Scheduler(plan, build_executor(stage), RecordingGates(reviewer, store), store=store, resume=True, stop_requested=stop_requested_for(store), 
                           on_stage_approved=chain_hooks(integrate_on_approval(store, ws, plan), memory_on_approval(store, ws)), **kwargs).run()


def memory_on_approval(store: RunStore, ws: Workspace):
    """Keep the project memory current while Build runs: after each approved stage is merged, A15 commits the memory on the
    topic branch (best effort; the phase's end flushes again). A failed or stopped phase then leaves memory up to date."""
    def flush(stage: str, decision) -> None:
        try:
            MemoryKeeper(store).flush(ws)
        except Exception:  # noqa: BLE001, S110 - memory never fails a build stage
            pass
    return flush


def reopen_build_tasks(store: RunStore, back: dict[str, Any]) -> list[str]:
    """Send back to Build: the named build tasks of the approved plan run again with the reviewer's comment and the problems
    found in their files as feedback; their stage gates are asked again. Returns the reopened task ids."""
    plan = store.read_artifact("run_plan_approved")
    known = {t["id"] for t in plan["tasks"]}
    tasks = [t for t in back.get("tasks") or [] if t in known]
    unknown = [t for t in back.get("tasks") or [] if t not in known]
    if not tasks:
        raise ValueError(f"{back.get('gate', 'the gate')}: send back needs the build tasks to redo (one of {', '.join(sorted(known))})"
                         + (f"; unknown: {', '.join(unknown)}" if unknown else ""))
    problems = back.get("task_problems") or {}
    why = (f"Sent back to Build at {back.get('gate')} by {back.get('reviewer') or 'the reviewer'}: "
           f"{back.get('comment') or 'rework this component'}")
    feedback = {t: why + (f"\n\nProblems found in this task's files:\n{problems[t]}" if problems.get(t) else "") for t in tasks}
    store.append_event({"event": "tasks_reopened", "run_id": plan["run_id"], "tasks": tasks, "feedback": feedback,
                        "gate": back.get("gate")})
    return tasks


def reset_delivery(store: RunStore, ws: Workspace) -> None:
    """After a send back: Deliver starts over on the rebuilt topic (review, tests, package, ...). The old fix branches are
    dropped; they were made on the code that was rebuilt."""
    store.append_event({"event": "plan_reset", "run_id": f"{store.run_id}-delivery", "reason": "sent back to Build"})
    for task in ("testfix", "runfix"):
        ws.git("branch", "-D", task_branch(ws.rules, ws.topic, task), check=False)
    store.update_state(send_back=None)


async def deliver_with_send_back(store: RunStore, ws: Workspace, caller: AgentCaller, reviewer: GateService, *, push: bool = False,
                                 orch: Orchestration | None = None, subagents: SubagentPolicy | None = None,
                                 on_phase=None) -> RunResult:
    """The delivery phase; a send back to Build at G-REVIEW / G-TESTRUN reruns the named build tasks (Build phase, resumed) and
    then Deliver from the start, at most max_send_backs times (config/orchestration.yaml)."""
    from .stages import delivery

    orch = orch or Orchestration.load()
    limit = int(orch.data.get("max_send_backs", 2))
    sent = 0
    while True:
        if on_phase:
            on_phase("deliver")
        result = await delivery.run_delivery_phase(
            delivery.Delivery(caller, store, ws, push=push, fix_rounds=int(orch.get("delivery", "fix_rounds", 3))), reviewer, store,
            budget_usd=orch.budget("delivery", 5.0))
        if result.status != "sent_back":
            return result
        if sent >= limit:
            return RunResult("failed", f"{result.reason}; already sent back {sent} time(s), the limit (max_send_backs) is {limit}",
                             result.spent_usd, result.budget_usd, result.tasks, result.stages, result.max_concurrency)
        sent += 1
        reopen_build_tasks(store, store.load_state().get("send_back") or {})
        if on_phase:
            on_phase("build")
        build = await run_build_phase(store, ws, caller, reviewer, scheduler_kwargs=orch.scheduler_kwargs("build"), subagents=subagents)
        if build.status != "completed":
            return build
        reset_delivery(store, ws)


def reviewer_for(kind: str, store: RunStore) -> GateService:
    from .inbox import InboxGates
    from .pipeline import ConsoleGates

    return InboxGates(store) if kind == "inbox" else ConsoleGates(store)


async def _main(args: argparse.Namespace) -> RunResult:
    from .llm import default_gateway
    from .stages import bugfix, release
    from .stages.callers import GatewayCaller

    orch = Orchestration.load()
    caller = GatewayCaller(default_gateway())
    if args.phase == "fix":
        if not args.bug:
            raise SystemExit("--bug is required for the fix phase")
        work_type = "hot_fix" if args.hot else "bug_fix"
        store = RunStore(args.runs, args.run_id) if (Path(args.runs) / args.run_id).exists() else \
            RunStore.create(args.runs, args.run_id, need=args.bug, work_type=work_type, topic_branch="")
        fix = bugfix.BugFix(caller, store, args.repo, args.bug, hint=work_type, worktree_root=worktree_root_default(args.repo))
        result = await bugfix.run_fix_phase(fix, wrap_reviewer(reviewer_for(args.gates, store), store), store,
                                            budget_usd=orch.budget("fix", 3.0))
        if fix.ws is not None:
            MemoryKeeper(store).flush(fix.ws)
        return result

    store = RunStore(args.runs, args.run_id)
    if not store.path.exists():
        raise SystemExit(f"run {args.run_id} not found under {args.runs}; run the design phase first (python -m platform_core.pipeline)")
    from .skills import use_overlay

    use_overlay(store.path / "overrides")  # the run's Stack & skills edits (G-STACK) apply to build, delivery and release
    reviewer = wrap_reviewer(reviewer_for(args.gates, store), store)
    ws = workspace_for(store, args.repo)
    keeper = MemoryKeeper(store)
    if args.phase == "build":
        result = await run_build_phase(store, ws, caller, reviewer, scheduler_kwargs=orch.scheduler_kwargs("build"),
                                       subagents=SubagentPolicy.load())
        keeper.flush(ws)
    elif args.phase == "deliver":
        result = await deliver_with_send_back(store, ws, caller, reviewer, push=args.push, orch=orch, subagents=SubagentPolicy.load())
        keeper.flush(ws)
    else:
        rel = release.Release(caller, store, ws, reviewer, push=args.push)
        result = await release.run_release_phase(rel, reviewer, store, budget_usd=orch.budget("release", 3.0))
        if rel.infra_branch in ws.branches():  # memory rides on the infra PR; the merged topic is not touched again
            keeper.flush(ws, rel.infra_branch)
    return result


def main() -> None:
    from .envfile import load_env

    load_env()
    parser = argparse.ArgumentParser(description="Run the build, delivery, release or fix phase")
    parser.add_argument("phase", choices=["build", "deliver", "release", "fix"])
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--runs", default="runs")
    parser.add_argument("--repo", required=True, help="target project repository (created for new development)")
    parser.add_argument("--push", action="store_true", help="push branches and open PRs (off by default)")
    parser.add_argument("--gates", choices=["console", "inbox"], default="console", help="where gates are answered")
    parser.add_argument("--bug", default="", help="fix phase: the bug report")
    parser.add_argument("--hot", action="store_true", help="fix phase: hot fix from main (PR into main only)")
    result = asyncio.run(_main(parser.parse_args()))
    print(json.dumps({"status": result.status, "reason": result.reason, "spent_usd": result.spent_usd}, indent=2))


if __name__ == "__main__":
    main()
