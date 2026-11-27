"""Run the phases after design from the terminal, on the run store the design phase filled.

    python -m platform_core.phases build   --run-id run-0001 --repo D:/GIT/leave-app
    python -m platform_core.phases deliver --run-id run-0001 --repo D:/GIT/leave-app [--push]
    python -m platform_core.phases release --run-id run-0001 --repo D:/GIT/leave-app [--push]

build    S6–S10 from the approved plan (run_plan_approved); creates the repo (A12) for new development when it is missing
deliver  S11–S15 on the integrated topic branch
release  S16–S19 after the topic branch is merged into development

Every gate is asked in the terminal. Nothing is pushed unless --push is given (and the repo has an `origin` remote).
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

import yaml

from governance.git_naming import GitRules

from .gates import GateService, RecordingGates
from .runstore import RunStore
from .scheduler import RunPlan, RunResult, Scheduler
from .stages.build import BuildStage, build_executor, integrate_on_approval
from .stages.callers import AgentCaller
from .workspace import Workspace

GIT_CONFIG = Path(__file__).resolve().parents[1] / "config" / "git.yaml"


def workspace_for(store: RunStore, repo: str | Path, rules: GitRules | None = None, worktree_root: str | Path | None = None) -> Workspace:
    """The target repo for a run: created with main/development/topic for new development, else the topic is ensured."""
    rules = rules or GitRules.load()
    state = store.load_state()
    topic = state.get("topic_branch") or "feature/initial-setup"
    root = worktree_root or yaml.safe_load(GIT_CONFIG.read_text(encoding="utf-8")).get("worktree_root") or Path(repo).parent / ".worktrees"
    ws = Workspace(repo, root, topic, rules)
    if not (Path(repo) / ".git").exists():
        if state.get("work_type", "new_development") != "new_development":
            raise FileNotFoundError(f"{repo} is not a git repository; only new development creates one")
        urs = store.read_artifact("urs_approved") if (store.path / "artifacts" / "urs_approved.json").exists() else {}
        ws.init_new(urs.get("title") or Path(repo).name)
    else:
        ws.ensure_topic()
    return ws


async def run_build_phase(store: RunStore, ws: Workspace, caller: AgentCaller, reviewer: GateService, max_parallel: int = 4) -> RunResult:
    plan = RunPlan.from_dict(store.read_artifact("run_plan_approved"))
    stage = BuildStage(caller, store, ws)
    return await Scheduler(plan, build_executor(stage), RecordingGates(reviewer, store), store=store, max_parallel=max_parallel,
                           on_stage_approved=integrate_on_approval(store, ws, plan)).run()


async def _main(args: argparse.Namespace) -> RunResult:
    from .llm import default_gateway
    from .pipeline import ConsoleGates
    from .stages import delivery, release
    from .stages.callers import GatewayCaller

    store = RunStore(args.runs, args.run_id)
    if not store.path.exists():
        raise SystemExit(f"run {args.run_id} not found under {args.runs}; run the design phase first (python -m platform_core.pipeline)")
    caller, gates = GatewayCaller(default_gateway()), ConsoleGates(store)
    ws = workspace_for(store, args.repo)
    if args.phase == "build":
        return await run_build_phase(store, ws, caller, gates)
    if args.phase == "deliver":
        return await delivery.run_delivery_phase(delivery.Delivery(caller, store, ws, push=args.push), gates, store)
    return await release.run_release_phase(release.Release(caller, store, ws, gates, push=args.push), gates, store)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the build, delivery or release phase with terminal gates")
    parser.add_argument("phase", choices=["build", "deliver", "release"])
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--runs", default="runs")
    parser.add_argument("--repo", required=True, help="target project repository (created for new development)")
    parser.add_argument("--push", action="store_true", help="push branches and open PRs (off by default)")
    result = asyncio.run(_main(parser.parse_args()))
    print(json.dumps({"status": result.status, "reason": result.reason, "spent_usd": result.spent_usd}, indent=2))


if __name__ == "__main__":
    main()
