"""Delivery phase S11–S15 (blueprint §9, §9.1): review, test run, package, local run with security and
performance testing, local acceptance, pull request. Runs on the integrated topic branch.

Honesty rules: a tool that is not installed or a Docker engine that is not running is reported, never
faked; S14 refuses to pass without a running app (E4). Pushing and opening a PR happen only when
push=True and the repository has an `origin` remote.

Bug-fix agent (stages/autofix.py): when tests fail in S12, or the application does not start or answer in S14, up to
fix_rounds rounds of A14 failure-triage + A5/A7 scoped-fix run on a fix branch (<topic>--testfix, <topic>--runfix). The
test-run fixes are merged into the topic when G-TESTRUN is approved; G-TESTRUN offers no approve while tests still fail
(request changes = more fix rounds with the comment, send back = rebuild the named build tasks). Local-run fixes are merged at
once when they make the application run, and listed at G-LOCAL. A failure that the same run would repeat is not retried.

Repository layout (governance/layout.py): the approved architecture's layout names the packaging files (Dockerfile, compose
file, requirements, env example, release notes, health route), the test folders, pytest's pythonpath and the coverage folders.
Every `docker compose` call names the layout's compose file with -f and the repository (or worktree) as --project-directory, so
paths inside the compose file are relative to the repository root wherever the file lives.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from governance import layout as L
from governance.architecture_checks import entry_point
from governance.code_checks import check_bundle
from governance.urs_checks import failures

from ..gates import GateDecision
from ..layout import run_layout
from ..runstore import RunStore
from ..scheduler import RunPlan, TaskContext, TaskOutcome
from ..skills import SkillCatalog
from ..tools import Runner, default_runner, docker_available, k6_script, run_k6, run_pytest, run_scanners, scan_trivy
from ..workspace import Workspace
from .autofix import AutoFixer, Check
from .base import FinalFailure, SkillRunner, StageFailed
from .callers import AgentCaller

REVIEWER, DEVOPS = "a08-code-review", "a10-devops"
HttpGet = Callable[[str], int]


class SecurityBlocked(StageFailed):
    """E3: a critical security finding; cannot be waived."""

    retry = False


ENVIRONMENT_PROBLEMS = ("port is already allocated", "address already in use", "only one usage of each socket address",
                        "cannot connect to the docker daemon", "error during connect", "no space left on device",
                        "pull access denied", "tls handshake timeout", "i/o timeout")
ALL_DECISIONS = ("approve", "request_changes", "send_back", "reject")


def http_status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:  # noqa: BLE001
        return 0


DELIVERY_STAGES = [
    ("S11", "Review", "G-REVIEW", "review", REVIEWER, []),
    ("S12", "Test run", "G-TESTRUN", "test-run", "a09-test", ["review"]),
    ("S13", "Package", "G-PACKAGE", "package", DEVOPS, ["test-run"]),
    ("S14", "Local environment", None, "local-env", "a17-local-runner", ["package"]),
    ("S14a", "Security testing", "G-SECURITY", "security-test", "a20-security", ["local-env"]),
    ("S14b", "Performance testing", "G-PERF", "perf-test", "a21-performance", ["local-env"]),
    ("S14c", "Local acceptance", "G-LOCAL", "local-acceptance", "a17-local-runner", ["security-test", "perf-test"]),
    ("S15", "Pull request", "G-PR", "pull-request", "w1-work-type", ["local-acceptance"]),
]


def delivery_plan(run_id: str, work_type: str, topic: str, budget_usd: float) -> RunPlan:
    return RunPlan.from_dict({
        "run_id": f"{run_id}-delivery", "work_type": work_type, "topic_branch": topic, "budget_usd": budget_usd,
        "stages": [{"name": s, "title": t, "gate": g} for s, t, g, *_ in DELIVERY_STAGES],
        "tasks": [{"id": tid, "stage": s, "agent_id": a, "depends_on": d} for s, _, _, tid, a, d in DELIVERY_STAGES],
    })


class Delivery(SkillRunner):
    def __init__(self, caller: AgentCaller, store: RunStore, workspace: Workspace, catalog: SkillCatalog | None = None,
                 runner: Runner = default_runner, http_get: HttpGet = http_status, push: bool = False,
                 coverage_threshold: float = 90.0, review_batch_chars: int = 120_000, max_attempts: int = 2,
                 fix_rounds: int = 3, health_tries: int = 30):
        super().__init__(caller, catalog)
        self.store, self.ws, self.runner, self.http_get, self.push = store, workspace, runner, http_get, push
        self.coverage_threshold, self.batch_chars, self.max_attempts = coverage_threshold, review_batch_chars, max_attempts
        self.fix_rounds, self.health_tries = fix_rounds, health_tries
        arch = self._artifact("architecture_approved")
        self.layout = L.of(arch) if arch else run_layout(store)  # the repository layout the application is built in
        self.fixer = AutoFixer(caller, workspace, catalog, layout=self.layout, arch=arch)
        self._last_tests: dict[str, Any] = {}
        self._last_env: dict[str, Any] = {}

    def _artifact(self, name: str, default: Any = None) -> Any:
        try:
            return self.store.read_artifact(name)
        except FileNotFoundError:
            return default

    def _pytest_setup(self, repo: Path) -> dict[str, list[str]]:
        """Test folders, pythonpath and coverage folders of the layout that exist in `repo` (governance.layout.pytest_setup)."""
        return L.pytest_setup(self.layout, self._artifact("architecture_approved"), exists=lambda p: (Path(repo) / p).exists())

    def _compose(self, cwd: Path, *args: str, project: str | None = None, need_file: bool = False) -> list[str]:
        """`docker compose` for the layout's compose file with `cwd` (the repository or a worktree) as the project directory,
        so the file's relative paths (build context, dockerfile, volumes) are relative to the repository root. -f is left out
        only when the file is not there and the command does not need it (down, logs and images find the project by name)."""
        compose = L.packaging(self.layout).get("compose") or "compose.yaml"
        files = ["-f", compose] if need_file or (Path(cwd) / compose).is_file() else []
        return ["docker", "compose", *(["-p", project] if project else []), *files, "--project-directory", str(cwd), *args]

    def _arch(self) -> dict[str, Any]:
        arch = self._artifact("architecture_approved")
        if arch is None:
            raise StageFailed("no approved architecture in this run or in the project memory (.agentic/memory/architecture.json); "
                              "packaging and the local run need the deployment view")
        return arch

    def _topic_checkout(self) -> Path:
        self.ws.git("checkout", "-q", self.ws.topic)
        return self.ws.repo

    # ---- S11 Review ---------------------------------------------------------------------------

    def _diff_batches(self) -> tuple[list[str], list[str]]:
        files = self.ws.git("diff", "--name-only", f"{self.ws.rules.integration}...{self.ws.topic}").splitlines()
        batches, current = [], ""
        for path in files:
            part = self.ws.git("diff", f"{self.ws.rules.integration}...{self.ws.topic}", "--", path)
            if current and len(current) + len(part) > self.batch_chars:
                batches.append(current)
                current = ""
            current += part + "\n"
        if current:
            batches.append(current)
        return files, batches

    async def review(self, ctx: TaskContext) -> TaskOutcome:
        repo = self._topic_checkout()
        scans = await asyncio.to_thread(run_scanners, repo, self.runner, self._pytest_setup(repo)["tests"])
        files, batches = self._diff_batches()
        arch, req = self._artifact("architecture_approved", {}), self._artifact("requirements_approved", {})
        context = json.dumps({"threats": arch.get("threats", []), "endpoints": arch.get("endpoints", []),
                              "requirements": req.get("functional", []), "acceptance_criteria": [a["id"] for a in req.get("acceptance_criteria", [])],
                              "scanner_findings": [f for s in scans for f in s.findings]}, ensure_ascii=False)
        calls: list[str] = []
        jobs = [self.run_skill(REVIEWER, skill, f"<context>\n{context}\n</context>\n\n<diff>\n{batch}\n</diff>", ctx.run_id, calls)
                for batch in batches for skill in ("code-review", "security-review")]
        jobs.append(self.run_skill(REVIEWER, "traceability-check",
                                   f"<context>\n{context}\n</context>\n\n<changed_files>\n" + "\n".join(files) + "\n</changed_files>",
                                   ctx.run_id, calls))
        results = await asyncio.gather(*jobs)
        findings = [f for s in scans for f in s.findings] + [f for data, _ in results for f in data["findings"]]
        findings = [{"id": f"REV-{i:03d}", **f} for i, f in enumerate(findings, 1)]
        blocking = [f for f in findings if f["severity"] == "critical" and f["category"] == "security"]
        report = {"scanners": [s.as_dict() for s in scans], "findings": findings, "files_reviewed": files, "batches": len(batches),
                  "counts": {s: sum(1 for f in findings if f["severity"] == s) for s in ("critical", "major", "minor")},
                  "summaries": [data["summary"] for data, _ in results]}
        self.store.write_artifact("review_report", report)
        if blocking:
            raise SecurityBlocked("E3: critical security findings block the run: " + "; ".join(f"{f['id']} {f['file']}: {f['issue']}" for f in blocking))
        not_run = [s.tool for s in scans if s.status == "not_run"]
        return TaskOutcome(cost_usd=round(sum(c for _, c in results), 6), artifacts={"review_report": report}, summary=(
            f"{len(files)} files, {report['counts']['critical']} critical / {report['counts']['major']} major / "
            f"{report['counts']['minor']} minor findings" + (f"; scanners not run: {', '.join(not_run)}" if not_run else "")))

    # ---- S12 Test run -------------------------------------------------------------------------

    def _fix_context(self) -> dict[str, Any]:
        arch, req = self._artifact("architecture_approved", {}), self._artifact("requirements_approved", {})
        return {"app_entry": entry_point(arch) if arch else None, "stack": arch.get("stack"),
                "components": [{k: c[k] for k in ("id", "name", "kind", "module_path")} for c in arch.get("components", [])],
                "acceptance_criteria": [a["id"] for a in req.get("acceptance_criteria", [])]}

    async def _test_check(self, path: Path) -> Check:
        result = await asyncio.to_thread(run_pytest, path, self.runner, 900, self._pytest_setup(path))
        self._last_tests = result
        failing = set(result["failed_tests"])
        if result["tests"] == 0:
            failing.add("no tests ran")
        if result["exit_code"] not in (0, 1, 5) or result["timed_out"]:
            failing.add(f"pytest exit {result['exit_code']}" + (" (timed out)" if result["timed_out"] else ""))
        if (result["failures"] or result["errors"]) and not result["failed_tests"]:
            failing.add(f"{result['failures']} failures, {result['errors']} errors")
        summary = f"{result['tests']} tests, {result['failures']} failures, {result['errors']} errors"
        details = "\n\n".join(f"{d['test']}\n{d['message']}" for d in result.get("failure_details", [])[:25])
        report = (f"{summary}\nFailing: {', '.join(result['failed_tests'][:40])}\n\nFailure details:\n{details}\n\n"
                  f"pytest output (end):\n{result['output_tail']}")
        return Check(not failing, frozenset(failing), report, summary)

    async def test_run(self, ctx: TaskContext) -> TaskOutcome:
        """Run the tests on the topic; when they fail (or the reviewer asked for changes), the bug-fix agent works on
        <topic>--testfix until they pass or fix_rounds are used. Failing tests do not fail the task: G-TESTRUN shows them
        and offers more fix rounds, a send back to Build, or reject (no approve)."""
        self._topic_checkout()
        wt = self.ws.fix_worktree("testfix")
        outcome = None
        try:
            final = await self._test_check(wt.path)
            if (not final.ok or ctx.feedback) and self.fix_rounds:
                context = {**self._fix_context(), "pytest": self._pytest_setup(wt.path)}
                outcome = await self.fixer.fix(wt, self._test_check, final, kind="test run", run_id=ctx.run_id, rounds=self.fix_rounds,
                                               feedback=ctx.feedback, context=context,
                                               always_read=[entry_point(self._artifact("architecture_approved", {}))["file"]])
                final = outcome.final
                if outcome.rounds and outcome.rounds[-1].result == "reverted":
                    final = await self._test_check(wt.path)  # report the code on the branch, not the round that was undone
        finally:
            self.ws.remove_worktree(wt)
        result = dict(self._last_tests)
        fix_branch = wt.branch
        ahead = self.ws.commits_ahead(fix_branch)
        if not ahead:
            self.ws.git("branch", "-D", fix_branch, check=False)
        cov = result.get("coverage_percent")
        report = {**{k: v for k, v in result.items() if k != "failure_details"}, "passed": final.ok,
                  "failing": sorted(final.failing)[:200], "fix_branch": fix_branch if ahead else None, "fix_commits": ahead,
                  "fix_rounds": outcome.as_dicts() if outcome else [], "fix_calls": outcome.calls if outcome else [],
                  "coverage_low": cov is not None and cov < self.coverage_threshold, "coverage_threshold": self.coverage_threshold}
        self.store.write_artifact("test_report", report)
        rounds = outcome.rounds if outcome else []
        fixed = (f"; bug-fix agent: {sum(r.result == 'kept' for r in rounds)} of {len(rounds)} rounds kept, "
                 f"{ahead} commit(s) on {fix_branch} (merged when G-TESTRUN is approved)") if rounds else ""
        if final.ok:
            text = f"{result['tests']} tests passed" + (f", coverage {cov}%" if cov is not None else ", coverage not measured")
            if report["coverage_low"]:
                text += f" (below {self.coverage_threshold}%: approving needs a reason)"
        else:
            text = (f"STILL FAILING: {final.summary}; {', '.join(sorted(final.failing)[:8])}. Request changes for more fix rounds "
                    "(say what to look at), send back to Build to rebuild components, or reject")
        return TaskOutcome(cost_usd=outcome.cost_usd if outcome else 0.0, artifacts={"test_report": report}, summary=text + fixed)

    # ---- gate options: send back to Build -----------------------------------------------------------

    def build_tasks(self) -> dict[str, list[str]]:
        """Build task id -> the files it wrote (from its build-<task> artifact)."""
        plan = self._artifact("run_plan_approved", {"tasks": []})
        out = {}
        for t in plan.get("tasks", []):
            art = self._artifact(f"build-{t['id']}")
            out[t["id"]] = list(art.get("files", [])) if art else []
        return out

    def task_problems(self, stage: str) -> dict[str, str]:
        """For each build task, the problems a send back would hand it: review findings in its files (G-REVIEW) or the
        failing tests and the files the failures name (G-TESTRUN)."""
        owners: dict[str, str] = {}
        for task, files in self.build_tasks().items():
            for f in files:
                owners.setdefault(f, task)
        problems: dict[str, list[str]] = {}
        if stage == "S11":
            report = self._artifact("review_report", {"findings": []})
            for f in report["findings"]:
                task = owners.get(str(f.get("file", "")).replace("\\", "/").lstrip("./"))
                if task and f.get("severity") in ("critical", "major"):
                    problems.setdefault(task, []).append(f"{f['id']} {f['severity']} {f['file']}:{f.get('line', '')} {f['issue']}")
        elif stage == "S12":
            report = self._artifact("test_report", {})
            text = "\n".join(report.get("failing", [])) + "\n" + report.get("output_tail", "")
            norm = text.replace("\\", "/")
            dotted = {p[:-3].replace("/", "."): p for p in owners if p.endswith(".py")}
            for path, task in owners.items():
                if path in norm or any(d in norm for d, p in dotted.items() if p == path):
                    problems.setdefault(task, []).append(f"failing: {path}")
        return {t: "\n".join(v[:40]) for t, v in problems.items()}

    def gate_options(self, stage: str) -> tuple[tuple[str, ...] | None, dict[str, Any]]:
        if stage not in ("S11", "S12"):
            return None, {}
        problems = self.task_problems(stage)
        data = {"build_tasks": sorted(self.build_tasks()), "suggested_tasks": sorted(problems), "task_problems": problems}
        if stage == "S12" and not self._artifact("test_report", {}).get("passed", True):
            return ("request_changes", "send_back", "reject"), data
        return ALL_DECISIONS, data

    # ---- S13 Package --------------------------------------------------------------------------

    def check_package(self, bundle: dict[str, Any], arch: dict[str, Any]) -> list[str]:
        """The packaging files are where the architecture's layout puts them (python-web-v1: Dockerfile, compose.yaml and
        .env.example at the root), the compose file has exactly the deployment view's services and ports, and the env example
        names every variable without a value."""
        layout = L.of(arch)
        pack = L.packaging(layout)
        dockerfile, compose_file, env_file = pack.get("dockerfile"), pack.get("compose"), pack.get("env_example")
        problems = failures(check_bundle(bundle, L.package_scope(layout)))
        files = {f["path"]: f["content"] for f in bundle["files"]}
        for required in (dockerfile, compose_file, env_file):
            if required and required not in files:
                problems.append(f"P {required} is missing")
        if compose_file in files:
            try:
                compose = yaml.safe_load(files[compose_file]) or {}
            except yaml.YAMLError as exc:
                return [*problems, f"P {compose_file} is not valid YAML: {exc}"]
            services = compose.get("services") or {}
            for s in arch["deployment"]["services"]:
                svc = services.get(s["name"])
                if svc is None:
                    problems.append(f"P {compose_file} has no service {s['name']!r}")
                    continue
                ports = [str(p) for p in svc.get("ports", [])]
                problems += [f"P service {s['name']} must publish {p}" for p in s["ports"] if p not in ports]
            extra = set(services) - {s["name"] for s in arch["deployment"]["services"]}
            problems += [f"P {compose_file} has unexpected service {e!r}" for e in sorted(extra)]
        if env_file in files:
            entries = dict(line.split("=", 1) for line in files[env_file].splitlines() if "=" in line and not line.startswith("#"))
            needed = {v for s in arch["deployment"]["services"] for v in s["env_vars"]}
            problems += [f"P {env_file} is missing {v}" for v in sorted(needed - set(entries))]
            problems += [f"P {env_file} must not contain a value for {k}" for k, v in entries.items() if v.strip()]
        return problems

    async def package(self, ctx: TaskContext) -> TaskOutcome:
        arch = self._arch()
        layout = L.of(arch)
        urs, req = self._artifact("urs_approved", {}), self._artifact("requirements_approved", {})
        on_topic = self.ws.files_on_topic()
        folders = {f.rsplit("/", i)[0] for f in on_topic for i in range(1, f.count("/") + 1)}
        pythonpath = L.pytest_setup(layout, arch, exists=lambda p: p in folders)["pythonpath"]
        context = json.dumps({"deployment": arch["deployment"], "components": arch["components"], "endpoints": arch["endpoints"],
                              "app_entry": entry_point(arch),
                              "stack": arch["stack"], "title": urs.get("title"), "requirements": req.get("functional", []),
                              "files_on_topic": on_topic, "file_scope": L.package_scope(layout),
                              "layout": layout.get("name"), "packaging": L.packaging(layout), "pythonpath": pythonpath},
                             ensure_ascii=False)
        calls: list[str] = []
        cost, problems = 0.0, ctx.feedback
        for attempt in range(1, self.max_attempts + 1):
            user = f"<context>\n{context}\n</context>" + (f"\n\n<review_feedback>\n{problems}\n</review_feedback>" if problems else "")
            (docker, c1), (notes, c2) = await asyncio.gather(self.run_skill(DEVOPS, "dockerize", user, ctx.run_id, calls),
                                                             self.run_skill(DEVOPS, "release-notes", user, ctx.run_id, calls))
            cost += c1 + c2
            bundle = {"files": docker["files"] + notes["files"], "notes": docker["notes"] + notes["notes"]}
            failed = self.check_package(bundle, arch)
            if not failed:
                wt = self.ws.task_worktree("package")
                commit = self.ws.commit_files(wt, bundle["files"], "build(devops): Docker packaging and release notes", ctx.run_id)
                info = {"branch": wt.branch, "commit": commit, "files": [f["path"] for f in bundle["files"]], "attempts": attempt}
                ok, why = docker_available(self.runner)
                if ok:
                    probe = self.runner(self._compose(wt.path, "config", "-q", need_file=True), wt.path, 60)
                    info["compose_config"] = "valid" if probe.code == 0 else f"invalid: {probe.stderr[:200]}"
                else:
                    info["compose_config"] = f"not_run: {why}"
                info["dependency_scan"] = scan_trivy(".", self.runner, wt.path, mode="fs").as_dict()
                self.ws.remove_worktree(wt)
                return TaskOutcome(cost_usd=round(cost, 6), artifacts={"package": info},
                                   summary=f"{len(bundle['files'])} files on {wt.branch}; compose check {info['compose_config']}; "
                                           f"dependency scan {info['dependency_scan']['status']}")
            problems = "The automated packaging checks failed:\n- " + "\n- ".join(failed)
        raise StageFailed(f"Package not accepted after {self.max_attempts} attempts (E2). Last problems:\n{problems}")

    # ---- S14 Local environment, security, performance, acceptance ----------------------------

    def _app_port(self) -> str:
        arch = self._arch()
        app = next((s for s in arch["deployment"]["services"] if not s["image"]), arch["deployment"]["services"][0])
        return app["ports"][0].split(":")[0] if app["ports"] else "8000"

    async def _run_check(self, path: Path, project: str) -> Check:
        """docker compose up in `path`, then /health and the GET smoke checks; on failure the application's logs."""
        base = f"http://127.0.0.1:{self._app_port()}"
        up = self.runner(self._compose(path, "up", "-d", "--build", project=project, need_file=True), path, 900)
        self._last_env = {"project": project, "url": base, "health": 0, "smoke": [], "ok": False}
        if up.code != 0:
            out = (up.stderr or up.stdout)[-6000:]
            return Check(False, frozenset({"docker compose up"}), f"docker compose up failed:\n{out}", "docker compose up failed")
        status = 0
        for _ in range(self.health_tries):
            status = self.http_get(f"{base}/health")
            if status == 200:
                break
            await asyncio.sleep(2)
        openapi = self._artifact("openapi", {"paths": {}})
        smoke = [{"path": p, "status": self.http_get(base + p)} for p, ops in openapi["paths"].items() if "get" in ops and "{" not in p]
        failing = ({f"health {status}"} if status != 200 else set()) | {f"GET {s['path']} -> {s['status']}" for s in smoke
                                                                        if not 0 < s["status"] < 500}
        self._last_env = {"project": project, "url": base, "health": status, "smoke": smoke, "ok": not failing}
        if not failing:
            return Check(True, frozenset(), "", f"app up at {base}")
        logs = self.runner(self._compose(path, "logs", "--no-color", "--tail", "150", project=project), path, 120)
        report = (f"health {base}/health -> {status}\nsmoke: {smoke}\n\ndocker compose logs (end):\n"
                  f"{(logs.stdout + logs.stderr)[-8000:]}")
        return Check(False, frozenset(failing), report, f"the application does not answer: {', '.join(sorted(failing)[:5])}")

    def _down(self, project: str, cwd: Path) -> None:
        self.runner(self._compose(cwd, "down", "-v", project=project), cwd, 300)

    async def local_env(self, ctx: TaskContext) -> TaskOutcome:
        """Start the application with Docker Compose and check it answers. When it does not, the bug-fix agent works on
        <topic>--runfix (rebuilding and checking after each round); a fix that makes it run is merged into the topic and the
        application is started again from the topic. Not retried: the same code would fail the same way."""
        ok, why = docker_available(self.runner)
        if not ok:
            raise FinalFailure(f"E4: the local run needs a running Docker engine ({why}). Start Docker Desktop, then Resume.")
        repo = self._topic_checkout()
        project = re.sub(r"[^a-z0-9]", "", ctx.run_id.lower())[:30] or "agentic"
        check = await self._run_check(repo, project)
        outcome, merged = None, []
        if not check.ok and any(p in check.report.lower() for p in ENVIRONMENT_PROBLEMS):
            self._down(project, repo)
            raise FinalFailure(f"E4: the local run failed because of this computer, not the code: {check.report[:600]}\n"
                               "Fix it (free the port, start Docker), then Resume.")
        if not check.ok and self.fix_rounds:
            self._down(project, repo)
            wt = self.ws.fix_worktree("runfix")
            try:
                pack = L.packaging(self.layout)
                deploy_files = [pack[k] for k in ("compose", "dockerfile", "requirements", "env_example") if pack.get(k)]
                outcome = await self.fixer.fix(wt, lambda p: self._run_check(p, project), check, kind="local run", run_id=ctx.run_id,
                                               rounds=self.fix_rounds, context={**self._fix_context(),
                                                                                "deployment": self._arch()["deployment"],
                                                                                "packaging": pack},
                                               always_read=[*deploy_files, entry_point(self._arch())["file"]])
            finally:
                self._down(project, wt.path)
                self.ws.remove_worktree(wt)
            branch = wt.branch
            if outcome.final.ok and self.ws.commits_ahead(branch):
                merged = self.ws.integrate([branch])
                repo = self._topic_checkout()
                check = await self._run_check(repo, project)
            else:
                check = outcome.final
        report = {**self._last_env, "fix_rounds": outcome.as_dicts() if outcome else [], "fixes_merged": merged,
                  "fix_calls": outcome.calls if outcome else []}
        self.store.write_artifact("local_env", report)
        cost = outcome.cost_usd if outcome else 0.0
        if not check.ok:
            self._down(project, repo)
            failed = FinalFailure(f"local run failed{' after ' + str(len(outcome.rounds)) + ' fix rounds' if outcome else ''}: "
                                  f"{check.summary}\n{check.report[-800:]}\nResume runs the bug-fix agent again.")
            failed.cost_usd = cost
            raise failed
        fixed = f"; the bug-fix agent fixed it ({', '.join(merged)} merged into {self.ws.topic})" if merged else ""
        return TaskOutcome(cost_usd=cost, artifacts={"local_env": report},
                           summary=f"app up at {report['url']}; {len(report['smoke'])} smoke checks passed{fixed}")

    def _local_images(self) -> list[str]:
        """Images of the S14 compose project (for the trivy image scan)."""
        project = self._artifact("local_env", {}).get("project", "")
        if not project:
            return []
        listed = self.runner(self._compose(self.ws.repo, "images", "--format", "json", project=project), self.ws.repo, 60)
        if listed.code != 0:
            return []
        try:
            rows = json.loads(listed.stdout or "[]")
        except ValueError:
            return []
        rows = rows if isinstance(rows, list) else [rows]
        return sorted({f"{r.get('Repository')}:{r.get('Tag') or 'latest'}" for r in rows if r.get("Repository")})

    async def security_test(self, ctx: TaskContext) -> TaskOutcome:
        arch = self._arch()
        tests = "\n".join(Path(self.ws.repo, p).read_text(encoding="utf-8", errors="ignore") for p in self.ws.files_on_topic()
                          if p.endswith(".py") and L.is_test_path(self.layout, p, arch))
        missing = [t["test_id"] for t in arch["threats"] if f"test_{t['test_id'].lower().replace('-', '_')}" not in tests.lower()]
        review = self._artifact("review_report", {"scanners": []})
        zap = {"tool": "owasp-zap", "status": "not_run", "detail": "image zaproxy/zap-stable not present (pull it to enable)"}
        if self.runner(["docker", "image", "inspect", "zaproxy/zap-stable"], self.ws.repo, 30).code == 0:
            url = self._artifact("local_env", {}).get("url", "")
            res = self.runner(["docker", "run", "--rm", "--network", "host", "zaproxy/zap-stable", "zap-baseline.py", "-t", url, "-I"],
                              self.ws.repo, 900)
            zap = {"tool": "owasp-zap", "status": "ok" if res.code == 0 else "findings", "detail": res.stdout[-1500:]}
        image_scans = [scan_trivy(img, self.runner, self.ws.repo).as_dict() for img in self._local_images()] or \
            [{"tool": "trivy", "status": "not_run", "findings": [], "detail": "no images from the local run to scan"}]
        critical = [f for scan in image_scans for f in scan["findings"] if f["severity"] == "critical"]
        report = {"threat_tests_missing": missing, "scanners": review["scanners"], "dast": zap, "image_scans": image_scans}
        self.store.write_artifact("security_report", report)
        if missing:
            raise StageFailed("threats without a security test: " + ", ".join(missing))
        if critical:
            raise SecurityBlocked(f"E3: {len(critical)} critical vulnerabilities in the images: "
                                  + "; ".join(f["issue"] for f in critical[:5]))
        return TaskOutcome(artifacts={"security_report": report},
                           summary=f"{len(arch['threats'])} threat tests present; DAST {zap['status']}; "
                                   f"image scan {', '.join(sorted({x['status'] for x in image_scans}))}")

    async def perf_test(self, ctx: TaskContext) -> TaskOutcome:
        req = self._artifact("requirements_approved", {"non_functional": []})
        targets = [{"id": n["id"], "metric": n["metric"]} for n in req["non_functional"] if n["category"] == "performance"]
        env = self._artifact("local_env", {})
        openapi = self._artifact("openapi", {"paths": {}})
        paths = [p for p, ops in openapi["paths"].items() if "get" in ops and "{" not in p]
        script = k6_script(env.get("url") or f"http://127.0.0.1:{self._app_port()}", paths, targets)
        k6 = run_k6(script, self.store.path / "perf", self.runner).as_dict()
        report = {"targets": targets, "load_test": k6, "script": str(self.store.path / "perf" / "load.js"),
                  "misses": [f["issue"] for f in k6["findings"]], "baseline": None, "regression": None}
        baseline_file = self._topic_checkout() / ".agentic" / "memory" / "perf-baseline.json"
        if k6["status"] == "ok" and baseline_file.exists():
            baseline = json.loads(baseline_file.read_text(encoding="utf-8"))
            current = json.loads(k6["detail"] or "{}").get("p95_ms")
            report["baseline"] = baseline
            if current and baseline.get("p95_ms") and current > 1.10 * baseline["p95_ms"]:
                report["regression"] = f"p95 {current:.0f} ms is more than 10 % above the baseline {baseline['p95_ms']:.0f} ms"
                report["misses"].append(report["regression"])
        self.store.write_artifact("perf_report", report)
        flag = ("; MISSED: " + "; ".join(report["misses"]) + " (approving needs a reason)") if report["misses"] else ""
        return TaskOutcome(artifacts={"perf_report": report},
                           summary=f"{len(targets)} performance targets; load test {k6['status']}{flag}")

    async def local_acceptance(self, ctx: TaskContext) -> TaskOutcome:
        env = self._artifact("local_env", {})
        tests = self._artifact("test_report", {})
        summary = {"url": env.get("url"), "security": self._artifact("security_report"), "performance": self._artifact("perf_report"),
                   "runtime_fixes": env.get("fix_rounds", []), "test_fixes": tests.get("fix_rounds", [])}
        self.store.write_artifact("local_acceptance", summary)
        fixes = [f"{len([r for r in summary['test_fixes'] if r['result'] == 'kept'])} test-run fix(es)" if summary["test_fixes"] else "",
                 f"{len([r for r in summary['runtime_fixes'] if r['result'] == 'kept'])} local-run fix(es) by the bug-fix agent"
                 if summary["runtime_fixes"] else ""]
        fixes = [f for f in fixes if f]
        return TaskOutcome(artifacts={"local_acceptance": summary},
                           summary=f"try the product at {env.get('url')}" + (f"; includes {' and '.join(fixes)}" if fixes else ""))

    # ---- S15 Pull request ------------------------------------------------------------------

    def pr_body(self) -> str:
        urs, req = self._artifact("urs_approved", {}), self._artifact("requirements_approved", {})
        tests, review = self._artifact("test_report", {}), self._artifact("review_report", {"counts": {}, "scanners": []})
        lines = [f"## {urs.get('title', 'Change')}", "", urs.get("summary", ""), "", "### Requirements covered", ""]
        bug = self._artifact("bug_investigation_approved")
        if bug:
            lines = [f"## Fix: {bug['summary']}", "", f"Root cause: {bug['root_cause']}", "",
                     f"Reproduced by `{bug['failing_test']}` (failed before, passes now).", "", "### Changed files", "",
                     *(f"- {f}" for f in bug["fix_files"]), "", "### Requirements covered", ""]
        lines += [f"- {f['id']}: {f['statement']}" for f in req.get("functional", [])]
        lines += ["", "### Evidence", "", f"- Tests: {tests.get('tests', 0)} passed, coverage {tests.get('coverage_percent')}%",
                  f"- Review: {review['counts']}",
                  f"- Scanners: {', '.join(s['tool'] + ' ' + s['status'] for s in review['scanners'])}",
                  f"- Local run: {self._artifact('local_env', {}).get('url', 'not run')}",
                  "", "Generated by agentic-platform; every stage was approved at its gate (see the run's approvals)."]
        return "\n".join(lines) + "\n"

    def rebase_and_retest(self, target: str) -> dict[str, Any]:
        """Blueprint §9: when the target moved since the topic was cut, rebase the topic onto it and run the tests again.
        A conflict is E5; failing tests after the rebase fail the stage."""
        if target not in self.ws.branches():
            return {"status": "skipped", "reason": f"no {target} branch"}
        base, head = self.ws.git("merge-base", self.ws.topic, target), self.ws.head(target)
        if base == head:
            return {"status": "up_to_date", "target_head": head}
        self.ws.git("checkout", "-q", self.ws.topic)
        out = self.ws.git("rebase", "-q", target, check=False)
        if self.ws.git("rev-parse", "-q", "--verify", "REBASE_HEAD", check=False) or (self.ws.repo / ".git" / "rebase-merge").exists():
            self.ws.git("rebase", "--abort", check=False)
            raise StageFailed(f"E5: rebasing {self.ws.topic} onto {target} conflicts; resolve by hand. {out[:300]}")
        tests = run_pytest(self.ws.repo, self.runner, setup=self._pytest_setup(self.ws.repo))
        result = {"status": "rebased", "onto": head, "topic_head": self.ws.head(self.ws.topic),
                  "tests": tests["tests"], "failures": tests["failures"] + tests["errors"], "failed_tests": tests["failed_tests"][:20]}
        if result["failures"]:
            raise StageFailed(f"after rebasing onto {target}, {result['failures']} test(s) fail: {', '.join(result['failed_tests'][:5])}")
        return result

    async def pull_request(self, ctx: TaskContext) -> TaskOutcome:
        target = self.ws.rules.production if self.ws.topic.startswith("hot_fix/") else self.ws.rules.integration
        rebase = await asyncio.to_thread(self.rebase_and_retest, target)
        body = self.pr_body() + (f"\nRebased onto `{target}` {rebase['onto'][:8]}; {rebase['tests']} tests passed again.\n"
                                 if rebase["status"] == "rebased" else "")
        remotes = self.ws.git("remote").split()
        info: dict[str, Any] = {"base": target, "head": self.ws.topic, "body": body, "status": "not_pushed", "rebase": rebase}
        if not self.push:
            info["reason"] = "push disabled (enable explicitly)"
        elif "origin" not in remotes:
            info["reason"] = "the repository has no 'origin' remote"
        else:
            self.ws.git("push", "-u", "origin", self.ws.topic)
            body_file = self.store.path / "pr-body.md"
            body_file.write_text(body, encoding="utf-8")
            res = self.runner(["gh", "pr", "create", "--base", target, "--head", self.ws.topic,
                               "--title", self._artifact("urs_approved", {}).get("title", self.ws.topic), "--body-file", str(body_file)],
                              self.ws.repo, 120)
            info.update(status="opened" if res.code == 0 else "failed", url=res.stdout.strip(), error=res.stderr.strip()[:300])
        self.store.write_artifact("pull_request", info)
        return TaskOutcome(artifacts={"pull_request": info}, summary=f"PR {info['status']} ({self.ws.topic} -> {target})")

    # ---- wiring ------------------------------------------------------------------------------

    def executors(self) -> dict[str, Callable[[TaskContext], Any]]:
        return {"S11": self.review, "S12": self.test_run, "S13": self.package, "S14": self.local_env, "S14a": self.security_test,
                "S14b": self.perf_test, "S14c": self.local_acceptance, "S15": self.pull_request}

    def router(self):
        table = self.executors()

        async def route(ctx: TaskContext) -> TaskOutcome:
            return await table[ctx.task.stage](ctx)
        return route

    def on_stage_approved(self, stage: str, decision: GateDecision | None) -> None:
        docs = self.store.path / "docs"
        docs.mkdir(exist_ok=True)
        if stage == "S11" and decision is not None:
            report = self.store.read_artifact("review_report")
            waivers = decision.data.get("waivers", {})
            levels = {f["id"]: f["severity"] for f in report["findings"]}
            bad = [w for w in waivers if levels.get(w) == "critical"]
            if bad:
                raise ValueError(f"critical findings cannot be waived: {', '.join(bad)}")
            lines = ["# Code review", "", f"Counts: {report['counts']}", ""]
            lines += [f"- {s['tool']}: {s['status']} {s['detail']}" for s in report["scanners"]]
            lines += ["", "| ID | Severity | Category | File | Issue | Waiver |", "|---|---|---|---|---|---|"]
            lines += [f"| {f['id']} | {f['severity']} | {f['category']} | {f['file']}:{f['line']} | {f['issue']} | {waivers.get(f['id'], '')} |"
                      for f in report["findings"]]
            (docs / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        elif stage == "S12":
            r = self.store.read_artifact("test_report")
            if not r.get("passed", True):
                raise ValueError("G-TESTRUN cannot be approved while tests fail")
            if r.get("coverage_low") and (decision is None or not decision.comment.strip()):
                raise ValueError(f"G-TESTRUN: coverage {r['coverage_percent']}% is below {r['coverage_threshold']}%; approving needs a reason")
            if r.get("fix_branch"):
                self.ws.integrate([r["fix_branch"]])
            rounds = "".join(f"\n- round {x['round']} {x['result']}: {x['summary']} ({', '.join(x['fix_files'])})" for x in r.get("fix_rounds", []))
            (docs / "test-report.md").write_text(f"# Test report\n\n- tests: {r['tests']}\n- failures: {r['failures']}\n"
                                                 f"- coverage: {r['coverage_percent']}\n"
                                                 + (f"\n## Bug-fix agent\n\nMerged from `{r['fix_branch']}`:{rounds}\n" if r.get("fix_branch") else ""),
                                                 encoding="utf-8")
        elif stage == "S13":
            self.ws.integrate([self.store.read_artifact("package")["branch"]])
        elif stage == "S14b" and decision is not None:
            misses = self.store.read_artifact("perf_report").get("misses") or []
            if misses and not decision.comment.strip():
                raise ValueError("G-PERF: a missed performance target or a regression can only be accepted with a reason")
        elif stage == "S14c":
            env = self._artifact("local_env")
            if env:
                self._down(env["project"], self.ws.repo)
        elif stage == "S15":
            (docs / "pr.md").write_text(self.store.read_artifact("pull_request")["body"], encoding="utf-8")


async def run_delivery_phase(delivery: Delivery, reviewer, store: RunStore, budget_usd: float = 5.0):
    from ..gates import RecordingGates
    from ..scheduler import Scheduler

    state = store.load_state()
    plan = delivery_plan(store.run_id, state.get("work_type", "new_development"), delivery.ws.topic, budget_usd)
    started = time.monotonic()
    from platform_core.run_control import stop_requested_for

    result = await Scheduler(plan, delivery.router(), RecordingGates(reviewer, store), store=store, max_parallel=2, resume=True,
                             stop_requested=stop_requested_for(store), gate_options=delivery.gate_options,
                             on_stage_approved=delivery.on_stage_approved).run()
    store.update_state(delivery_seconds=round(time.monotonic() - started, 1))
    return result
