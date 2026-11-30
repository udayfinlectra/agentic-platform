"""Bug fix (W3) and hot fix (W4) flows (blueprint §3.2): S1 Intake → S2b Bug investigation → S7b Scoped fix, then the
delivery phase (S11–S15) as for any topic branch. W4 starts from `main` and raises its PR to `main` only.

S2b  A14 reproduce-bug writes one failing pytest test; the platform runs it and it must FAIL (exit 1, not a collection error).
     The test goes into the tests folder of the affected component, as the repository layout says (governance/layout.py;
     python-web-v1 without an architecture in memory: tests/). A14 root-cause-analysis explains the cause and names the files
     to change (existing, outside the test folders). G-BUG. On approval the failing test is merged into the topic branch.
S7b  A5 (or A7 for UI-only files) scoped-fix changes only the approved files; the platform runs the failing test (must pass now)
     and the whole suite (must stay green), both with the layout's pytest setup (test folders, pythonpath). G-FIX. On approval
     the fix is merged into the topic branch.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from governance import layout as L
from governance.code_checks import check_bundle
from governance.git_naming import GitRules
from governance.urs_checks import failures

from ..gates import GateDecision
from ..layout import run_layout, start_run
from ..runstore import RunStore
from ..scheduler import RunPlan, TaskContext, TaskOutcome
from ..skills import SkillCatalog
from ..tools import Runner, default_runner, pytest_command, run_pytest
from ..workspace import Workspace
from .base import SkillRunner, StageFailed
from .callers import AgentCaller
from .intake import IntakeStage, context_text, intake_executor, layout_components
from .intake import finalize_on_approval as intake_finalize

INVESTIGATOR, BACKEND, UI = "a14-bug-investigator", "a05-backend", "a07-ui"
UI_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".vue", ".svelte", ".html", ".css", ".scss")

FIX_STAGES = [
    ("S1", "Intake", "G-INTAKE", "intake", "a11-intake", []),
    ("S2b", "Bug investigation", "G-BUG", "investigate", INVESTIGATOR, ["intake"]),
    ("S7b", "Scoped fix", "G-FIX", "fix", BACKEND, ["investigate"]),
]


def fix_plan(run_id: str, work_type: str, budget_usd: float) -> RunPlan:
    return RunPlan.from_dict({
        "run_id": f"{run_id}-fix", "work_type": work_type, "topic_branch": "decided-at-g-intake", "budget_usd": budget_usd,
        "stages": [{"name": s, "title": t, "gate": g} for s, t, g, *_ in FIX_STAGES],
        "tasks": [{"id": tid, "stage": s, "agent_id": a, "depends_on": d} for s, _, _, tid, a, d in FIX_STAGES],
    })


def fix_agent(files: list[str]) -> str:
    return UI if files and all(f.endswith(UI_SUFFIXES) for f in files) else BACKEND


def _component_tests(layout: dict[str, Any], comp: dict[str, Any]) -> str | None:
    """A component's tests folder. A component found from the folders alone (no architecture) has no name, so a tests folder
    named after it (python-web-v1: tests/<slug>/) is not known."""
    if comp.get("derived"):
        hit = L.match(layout, comp["kind"], comp["module_path"])
        if not hit or "{slug}" in (hit[0].get("tests") or ""):
            return None
    return L.component_paths(layout, comp)["tests"]


def bug_test_folder(layout: dict[str, Any], components: list[dict[str, Any]], affected_modules: list[str]) -> tuple[str, dict | None]:
    """(folder, component) for the test that reproduces a bug: the tests folder of the affected component (the most specific
    Python component that holds an affected module, else one inside it), else the layout's first test path (python-web-v1:
    tests/) and no component."""
    python = [c for c in components if L.component_paths(layout, c)["import_root"] is not None]
    for module in affected_modules:
        m = module.replace("\\", "/").strip().removeprefix("./").strip("/")
        if not m:
            continue
        holding = sorted((c for c in python if L.inside(m + "/", c["module_path"])), key=lambda c: -len(L.norm_dir(c["module_path"])))
        within = [c for c in python if L.inside(c["module_path"], m + "/")]
        for comp in [*holding, *within]:
            folder = _component_tests(layout, comp)
            if folder:
                return folder, comp
    return L.norm_dir(((layout.get("python") or {}).get("testpaths") or ["tests"])[0]), None


def _extra_pythonpath(setup: dict[str, list[str]]) -> list[str]:
    """The pythonpath to hand to pytest: nothing when it is only the repository root (pytest_command's default already)."""
    path = list(setup.get("pythonpath") or [])
    return [] if all(p in ("", ".") for p in path) else path


class BugFix(SkillRunner):
    def __init__(self, caller: AgentCaller, store: RunStore, repo: str | Path, need: str, *, hint: str = "bug_fix",
                 catalog: SkillCatalog | None = None, rules: GitRules | None = None, worktree_root: str | Path | None = None,
                 runner: Runner = default_runner, max_attempts: int = 2, max_context_chars: int = 60_000):
        super().__init__(caller, catalog)
        self.store, self.repo, self.need, self.hint = store, Path(repo), need, hint
        self.rules = rules or GitRules.load()
        self.worktree_root = Path(worktree_root or self.repo.parent / ".worktrees")
        self.runner, self.max_attempts, self.max_chars = runner, max_attempts, max_context_chars
        self.intake = IntakeStage(caller, catalog, self.rules)
        self.ws: Workspace | None = None

    # -- helpers --------------------------------------------------------------------------------

    def workspace(self) -> Workspace:
        if self.ws is None:
            intake = self.store.read_artifact("intake_approved")
            self.ws = Workspace(self.repo, self.worktree_root, intake["topic_branch"], self.rules)
            self.ws.ensure_topic()
        return self.ws

    def _files(self, paths: list[str]) -> dict[str, str]:
        ws, out, used = self.workspace(), {}, 0
        tracked = set(ws.files_on_topic())
        for p in paths:
            if p not in tracked:
                continue
            text = ws.git("show", f"{ws.topic}:{p}")
            if used + len(text) > self.max_chars:
                break
            out[p], used = text, used + len(text)
        return out

    def _relevant(self, intake: dict[str, Any], place: dict[str, Any]) -> list[str]:
        files = self.workspace().files_on_topic()
        mods = [m.rstrip("/") for m in intake["affected_modules"]]
        picked = [f for f in files if any(f == m or f.startswith(m + "/") for m in mods)]
        picked += [f for f in files if f.endswith(".py") and f not in picked and any(L.inside(f, d) for d in place["test_folders"])][:10]
        return picked or [f for f in files if f.endswith(".py")][:40]

    # -- repository layout ------------------------------------------------------------------------

    def layout(self) -> dict[str, Any]:
        """The run's repository layout: resolved once and kept with the run (the repository's .agentic/layout.yaml, a
        detected profile or the default; a run started from Run Settings already has one), and the approved architecture's
        once G-INTAKE has copied the architecture in project memory."""
        start_run(self.store, None, self.repo)
        return run_layout(self.store)

    def place(self, intake: dict[str, Any]) -> dict[str, Any]:
        """Where things are for this bug: the layout, the architecture the layout reads (project memory's, else the component
        folders found in the topic's files), the reproducing test's folder, file name and component, and the test folders."""
        layout = self.layout()
        files = self.workspace().files_on_topic()
        arch_file = self.store.path / "artifacts" / "architecture_approved.json"
        arch = dict(self.store.read_artifact("architecture_approved")) if arch_file.exists() else {}
        if not arch.get("components"):
            arch["components"] = layout_components(layout, files)
        arch["layout"] = layout
        folder, comp = bug_test_folder(layout, arch["components"], intake["affected_modules"])
        sub = L.norm_dir((layout.get("test_folders") or [""])[0]) if comp else ""
        testpaths = [L.norm_dir(t) for t in (layout.get("python") or {}).get("testpaths") or ["tests"]]
        dirs = {"/".join(parts[:i]) for f in files for parts in [f.split("/")] for i in range(1, len(parts))}
        return {"layout": layout, "arch": arch, "folder": folder, "component": comp, "test_file": f"{folder}{sub}test_bug_<short_name>.py",
                "test_folders": list(dict.fromkeys([folder, *testpaths])),
                "on_topic": lambda p: p in (".", "") or p.rstrip("/") in dirs}

    @staticmethod
    def _setup(place: dict[str, Any], cwd: Path | None = None) -> dict[str, list[str]]:
        """pytest's test folders, pythonpath and coverage folders for the layout: those in `cwd` (a worktree), else on the topic."""
        exists = (lambda p: (Path(cwd) / p).exists()) if cwd else place["on_topic"]
        return L.pytest_setup(place["layout"], place["arch"], exists=exists)

    def _task_context(self, place: dict[str, Any]) -> str:
        """The layout as the skills read it (task_context.layout): the test folders and file name, the affected component's
        folders and package, and the pythonpath the test imports resolve against."""
        layout, comp = place["layout"], place["component"]
        component = None
        if comp:
            paths = L.component_paths(layout, comp)
            component = {"name": comp.get("name"), "kind": comp["kind"], **{k: paths[k] for k in ("code", "import_root", "package", "tests")}}
        ctx = {"layout": {"name": layout.get("name"), "test_folder": place["folder"], "test_file": place["test_file"],
                          "allowed_test_folders": place["test_folders"], "component": component,
                          "pythonpath": self._setup(place)["pythonpath"]}}
        return f"<task_context>\n{json.dumps(ctx, ensure_ascii=False, indent=1)}\n</task_context>"

    def _pytest(self, place: dict[str, Any], cwd: Path, target: str) -> tuple[int, str]:
        res = self.runner(pytest_command(cwd, target, pythonpath=_extra_pythonpath(self._setup(place, cwd))), cwd, 600)
        return res.code, (res.stdout + res.stderr)[-3000:]

    # -- S2b ------------------------------------------------------------------------------------

    async def investigate(self, ctx: TaskContext) -> TaskOutcome:
        intake = self.store.read_artifact("intake_approved")
        ws = self.workspace()
        place = self.place(intake)
        folders = place["test_folders"]
        code = self._files(self._relevant(intake, place))
        base = (f"<bug_report>\n{self.need}\n</bug_report>\n\n<intake>\n{context_text(intake)}\n</intake>\n\n"
                f"{self._task_context(place)}\n\n<code>\n{json.dumps(code, ensure_ascii=False, indent=1)}\n</code>")
        calls: list[str] = []
        cost, problems = 0.0, ctx.feedback
        for attempt in range(1, self.max_attempts + 1):
            user = base + (f"\n\n<review_feedback>\n{problems}\n</review_feedback>" if problems else "")
            bundle, c = await self.run_skill(INVESTIGATOR, "reproduce-bug", user, ctx.run_id, calls)
            cost += c
            failed = failures(check_bundle(bundle, [f"{d}**" for d in folders]))
            tests = [f for f in bundle["files"] if re.fullmatch(r"test_[\w-]+\.py", f["path"].rsplit("/", 1)[-1])
                     and any(L.inside(f["path"], d) for d in folders)]
            if len(tests) != 1:
                failed.append(f"write exactly one test file {place['test_file']} (got {len(tests)})")
            if failed:
                problems = "The automated checks failed:\n- " + "\n- ".join(failed)
                continue
            wt = ws.task_worktree("investigate")
            try:
                commit = ws.commit_files(wt, bundle["files"], f"test(bug): failing test for {intake['name']}", ctx.run_id)
                exit_code, output = self._pytest(place, wt.path, tests[0]["path"])
            finally:
                ws.remove_worktree(wt)
            if exit_code == 0:
                problems = f"The test passes on the current code, so it does not reproduce the bug. Output:\n{output[-1200:]}"
                continue
            if exit_code != 1:
                problems = f"The test errors instead of failing (pytest exit {exit_code}: import/collection problem). Output:\n{output[-1200:]}"
                continue
            analysis_in = (base + f"\n\n<failing_test path=\"{tests[0]['path']}\">\n{tests[0]['content']}\n</failing_test>\n\n"
                           f"<test_output>\n{output}\n</test_output>")
            analysis, c = await self.run_skill(INVESTIGATOR, "root-cause-analysis", analysis_in, ctx.run_id, calls)
            cost += c
            tracked = set(ws.files_on_topic())
            bad = [f for f in analysis["fix_files"] if f not in tracked or L.is_test_path(place["layout"], f, place["arch"])]
            if bad:
                problems = f"fix_files must be existing files outside the test folders ({', '.join(folders)}): " + ", ".join(bad)
                continue
            report = {**analysis, "failing_test": tests[0]["path"], "test_branch": wt.branch, "test_commit": commit,
                      "test_output": output, "fix_agent": fix_agent(analysis["fix_files"]), "attempts": attempt, "calls": calls}
            return TaskOutcome(cost_usd=round(cost, 6), artifacts={"bug_investigation": report}, summary=(
                f"reproduced by {tests[0]['path']} (fails as expected); root cause: {analysis['root_cause'][:160]}; "
                f"fix in {', '.join(analysis['fix_files'])} by {report['fix_agent']}"))
        raise StageFailed(f"Bug not reproduced after {self.max_attempts} attempts (E2). Last problems:\n{problems}")

    # -- S7b ------------------------------------------------------------------------------------

    async def fix(self, ctx: TaskContext) -> TaskOutcome:
        inv = self.store.read_artifact("bug_investigation_approved")
        ws = self.workspace()
        place = self.place(self.store.read_artifact("intake_approved"))
        scope = list(inv["fix_files"])
        agent = inv["fix_agent"]
        test_source = ws.git("show", f"{ws.topic}:{inv['failing_test']}")
        approved = {k: inv[k] for k in ("summary", "root_cause", "fix_files", "fix_plan", "regression_risk")}
        base = (f"<bug_report>\n{self.need}\n</bug_report>\n\n<approved_investigation>\n{json.dumps(approved, indent=1)}\n"
                f"</approved_investigation>\n\n{self._task_context(place)}\n\n"
                f"<files_to_change>\n{json.dumps(self._files(scope), ensure_ascii=False, indent=1)}\n</files_to_change>\n\n"
                f"<failing_test path=\"{inv['failing_test']}\">\n{test_source}\n</failing_test>")
        calls: list[str] = []
        cost, problems = 0.0, ctx.feedback
        for attempt in range(1, self.max_attempts + 1):
            user = base + (f"\n\n<review_feedback>\n{problems}\n</review_feedback>" if problems else "")
            bundle, c = await self.run_skill(agent, "scoped-fix", user, ctx.run_id, calls)
            cost += c
            failed = failures(check_bundle(bundle, scope))
            if failed:
                problems = "The automated checks failed (only the approved files may change):\n- " + "\n- ".join(failed)
                continue
            wt = ws.task_worktree("fix")
            try:
                commit = ws.commit_files(wt, bundle["files"], f"fix({agent.split('-', 1)[1]}): {inv['summary'][:60]}", ctx.run_id)
                code, output = self._pytest(place, wt.path, inv["failing_test"])
                suite = run_pytest(wt.path, self.runner, setup=self._setup(place, wt.path)) if code == 0 else None
            finally:
                ws.remove_worktree(wt)
            if code != 0:
                problems = f"The failing test still fails after the fix. Output:\n{output[-1500:]}"
                continue
            if suite and (suite["failures"] or suite["errors"]):
                problems = f"The fix breaks other tests: {', '.join(suite['failed_tests'][:10])}\n{suite['output_tail'][-1000:]}"
                continue
            info = {"branch": wt.branch, "commit": commit, "files": [f["path"] for f in bundle["files"]], "agent": agent,
                    "failing_test_now": "passes", "suite": {k: suite[k] for k in ("tests", "failures", "errors")} if suite else None,
                    "attempts": attempt, "calls": calls}
            return TaskOutcome(cost_usd=round(cost, 6), artifacts={"fix": info}, summary=(
                f"{len(info['files'])} file(s) changed on {wt.branch}; {inv['failing_test']} passes; "
                f"suite {info['suite']['tests'] if suite else 0} tests green; attempts: {attempt}"))
        raise StageFailed(f"Fix not accepted after {self.max_attempts} attempts (E2). Last problems:\n{problems}")

    # -- wiring ------------------------------------------------------------------------------------

    def router(self):
        intake = intake_executor(self.intake, self.store, self.need, self.repo, hint=self.hint)
        table = {"S1": intake, "S2b": self.investigate, "S7b": self.fix}

        async def route(ctx: TaskContext) -> TaskOutcome:
            return await table[ctx.task.stage](ctx)
        return route

    def on_stage_approved(self, stage: str, decision: GateDecision | None) -> None:
        if stage == "S1":
            intake_finalize(self.store, self.rules)(stage, decision)
            intake = self.store.read_artifact("intake_approved")
            if intake["work_type"] not in ("bug_fix", "hot_fix"):
                raise ValueError(f"G-INTAKE approved work type {intake['work_type']}; the fix flow handles bug_fix and hot_fix only "
                                 "(use the design phase for the others)")
            if (self.store.path / "artifacts" / "current_architecture.json").exists():
                # the delivery stages (package, local run, security tests) work from the current architecture in memory
                self.store.write_artifact("architecture_approved", self.store.read_artifact("current_architecture"))
            self.workspace()
        elif stage == "S2b" and decision is not None:
            inv = self.store.read_artifact("bug_investigation")
            self.store.write_artifact("bug_investigation_approved", {**inv, "approved_by": decision.reviewer})
            self.workspace().integrate([inv["test_branch"]])
            self._doc("bug.md", "# Bug investigation\n\n" + f"{inv['summary']}\n\n## Root cause\n\n{inv['root_cause']}\n\n"
                      "## Fix plan\n\n" + "\n".join(f"1. {s}" for s in inv["fix_plan"]) + f"\n\nFiles: {', '.join(inv['fix_files'])}\n\n"
                      f"Failing test: `{inv['failing_test']}`\n\nRegression risk: {inv['regression_risk']}\n")
        elif stage == "S7b" and decision is not None:
            info = self.store.read_artifact("fix")
            self.workspace().integrate([info["branch"]])
            self._doc("fix.md", f"# Scoped fix\n\n- branch: {info['branch']} ({info['commit'][:8]})\n- files: {', '.join(info['files'])}\n"
                      f"- failing test now passes; suite {info['suite']}\n- approved by: {decision.reviewer}\n")

    def _doc(self, name: str, text: str) -> None:
        docs = self.store.path / "docs"
        docs.mkdir(exist_ok=True)
        (docs / name).write_text(text, encoding="utf-8")


async def run_fix_phase(fix: BugFix, reviewer, store: RunStore, *, budget_usd: float = 3.0, gates_wrapper=None):
    from ..gates import RecordingGates
    from ..scheduler import Scheduler

    gates = RecordingGates(reviewer, store)
    if gates_wrapper:
        gates = gates_wrapper(gates)
    plan = fix_plan(store.run_id, fix.hint, budget_usd)
    from platform_core.run_control import stop_requested_for

    return await Scheduler(plan, fix.router(), gates, store=store, max_parallel=1, resume=True, stop_requested=stop_requested_for(store), 
                           on_stage_approved=fix.on_stage_approved).run()
