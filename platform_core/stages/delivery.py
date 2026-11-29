"""Delivery phase S11–S15 (blueprint §9, §9.1): review, test run, package, local run with security and
performance testing, local acceptance, pull request. Runs on the integrated topic branch.

Honesty rules: a tool that is not installed or a Docker engine that is not running is reported, never
faked; S14 refuses to pass without a running app (E4). Pushing and opening a PR happen only when
push=True and the repository has an `origin` remote.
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

from governance.code_checks import check_bundle
from governance.urs_checks import failures

from ..gates import GateDecision
from ..runstore import RunStore
from ..scheduler import RunPlan, TaskContext, TaskOutcome
from ..skills import SkillCatalog
from ..tools import Runner, default_runner, docker_available, k6_script, run_k6, run_pytest, run_scanners, scan_trivy
from ..workspace import Workspace
from .base import SkillRunner, StageFailed
from .callers import AgentCaller

REVIEWER, DEVOPS = "a08-code-review", "a10-devops"
PACKAGE_SCOPE = ["Dockerfile", "compose.yaml", "requirements.txt", ".env.example", "RELEASE_NOTES.md", "backend/app/health.py"]
HttpGet = Callable[[str], int]


class SecurityBlocked(StageFailed):
    """E3: a critical security finding; cannot be waived."""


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
                 coverage_threshold: float = 90.0, review_batch_chars: int = 120_000, max_attempts: int = 2):
        super().__init__(caller, catalog)
        self.store, self.ws, self.runner, self.http_get, self.push = store, workspace, runner, http_get, push
        self.coverage_threshold, self.batch_chars, self.max_attempts = coverage_threshold, review_batch_chars, max_attempts

    def _artifact(self, name: str, default: Any = None) -> Any:
        try:
            return self.store.read_artifact(name)
        except FileNotFoundError:
            return default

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
        scans = await asyncio.to_thread(run_scanners, repo, self.runner)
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

    async def test_run(self, ctx: TaskContext) -> TaskOutcome:
        repo = self._topic_checkout()
        result = await asyncio.to_thread(run_pytest, repo, self.runner)
        problems = []
        if result["tests"] == 0:
            problems.append("no tests ran")
        if result["failures"] or result["errors"] or result["exit_code"] not in (0, 5) or result["timed_out"]:
            problems.append(f"{result['failures']} failures, {result['errors']} errors: {', '.join(result['failed_tests'][:10])}")
        cov = result["coverage_percent"]
        if cov is not None and cov < self.coverage_threshold:
            problems.append(f"coverage {cov}% is below {self.coverage_threshold}%")
        self.store.write_artifact("test_report", result)
        if problems:
            raise StageFailed("E2: test run failed: " + "; ".join(problems) + f"\n{result['output_tail'][-800:]}")
        return TaskOutcome(artifacts={"test_report": result}, summary=(
            f"{result['tests']} tests passed" + (f", coverage {cov}%" if cov is not None else ", coverage not measured")))

    # ---- S13 Package --------------------------------------------------------------------------

    def check_package(self, bundle: dict[str, Any], arch: dict[str, Any]) -> list[str]:
        problems = failures(check_bundle(bundle, PACKAGE_SCOPE))
        files = {f["path"]: f["content"] for f in bundle["files"]}
        for required in ("Dockerfile", "compose.yaml", ".env.example"):
            if required not in files:
                problems.append(f"P {required} is missing")
        if "compose.yaml" in files:
            try:
                compose = yaml.safe_load(files["compose.yaml"]) or {}
            except yaml.YAMLError as exc:
                return [*problems, f"P compose.yaml is not valid YAML: {exc}"]
            services = compose.get("services") or {}
            for s in arch["deployment"]["services"]:
                svc = services.get(s["name"])
                if svc is None:
                    problems.append(f"P compose.yaml has no service {s['name']!r}")
                    continue
                ports = [str(p) for p in svc.get("ports", [])]
                problems += [f"P service {s['name']} must publish {p}" for p in s["ports"] if p not in ports]
            extra = set(services) - {s["name"] for s in arch["deployment"]["services"]}
            problems += [f"P compose.yaml has unexpected service {e!r}" for e in sorted(extra)]
        if ".env.example" in files:
            entries = dict(line.split("=", 1) for line in files[".env.example"].splitlines() if "=" in line and not line.startswith("#"))
            needed = {v for s in arch["deployment"]["services"] for v in s["env_vars"]}
            problems += [f"P .env.example is missing {v}" for v in sorted(needed - set(entries))]
            problems += [f"P .env.example must not contain a value for {k}" for k, v in entries.items() if v.strip()]
        return problems

    async def package(self, ctx: TaskContext) -> TaskOutcome:
        arch = self._arch()
        urs, req = self._artifact("urs_approved", {}), self._artifact("requirements_approved", {})
        context = json.dumps({"deployment": arch["deployment"], "components": arch["components"], "endpoints": arch["endpoints"],
                              "stack": arch["stack"], "title": urs.get("title"), "requirements": req.get("functional", []),
                              "files_on_topic": self.ws.files_on_topic(), "file_scope": PACKAGE_SCOPE}, ensure_ascii=False)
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
                    probe = self.runner(["docker", "compose", "-f", "compose.yaml", "config", "-q"], wt.path, 60)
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

    async def local_env(self, ctx: TaskContext) -> TaskOutcome:
        ok, why = docker_available(self.runner)
        if not ok:
            raise StageFailed(f"E4: the local run needs a running Docker engine ({why}). Start Docker Desktop and re-run.")
        repo = self._topic_checkout()
        project = re.sub(r"[^a-z0-9]", "", ctx.run_id.lower())[:30] or "agentic"
        up = self.runner(["docker", "compose", "-p", project, "-f", "compose.yaml", "up", "-d", "--build"], repo, 900)
        if up.code != 0:
            raise StageFailed(f"docker compose up failed: {(up.stderr or up.stdout)[-800:]}")
        base = f"http://127.0.0.1:{self._app_port()}"
        status = 0
        for _ in range(30):
            status = self.http_get(f"{base}/health")
            if status == 200:
                break
            await asyncio.sleep(2)
        openapi = self._artifact("openapi", {"paths": {}})
        smoke = [{"path": p, "status": self.http_get(base + p)} for p, ops in openapi["paths"].items() if "get" in ops and "{" not in p]
        report = {"project": project, "url": base, "health": status, "smoke": smoke,
                  "ok": status == 200 and all(0 < s["status"] < 500 for s in smoke)}
        self.store.write_artifact("local_env", report)
        if not report["ok"]:
            self.runner(["docker", "compose", "-p", project, "down", "-v"], repo, 300)
            raise StageFailed(f"local run failed: health {status}, smoke {smoke}")
        return TaskOutcome(artifacts={"local_env": report}, summary=f"app up at {base}; {len(smoke)} smoke checks passed")

    def _local_images(self) -> list[str]:
        """Images of the S14 compose project (for the trivy image scan)."""
        project = self._artifact("local_env", {}).get("project", "")
        if not project:
            return []
        listed = self.runner(["docker", "compose", "-p", project, "images", "--format", "json"], self.ws.repo, 60)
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
                          if p.startswith("tests/") and p.endswith(".py"))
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
        summary = {"url": env.get("url"), "security": self._artifact("security_report"), "performance": self._artifact("perf_report")}
        self.store.write_artifact("local_acceptance", summary)
        return TaskOutcome(artifacts={"local_acceptance": summary}, summary=f"try the product at {env.get('url')}")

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
        tests = run_pytest(self.ws.repo, self.runner)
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
            (docs / "test-report.md").write_text(f"# Test report\n\n- tests: {r['tests']}\n- failures: {r['failures']}\n"
                                                 f"- coverage: {r['coverage_percent']}\n", encoding="utf-8")
        elif stage == "S13":
            self.ws.integrate([self.store.read_artifact("package")["branch"]])
        elif stage == "S14b" and decision is not None:
            misses = self.store.read_artifact("perf_report").get("misses") or []
            if misses and not decision.comment.strip():
                raise ValueError("G-PERF: a missed performance target or a regression can only be accepted with a reason")
        elif stage == "S14c":
            env = self._artifact("local_env")
            if env:
                self.runner(["docker", "compose", "-p", env["project"], "down", "-v"], self.ws.repo, 300)
        elif stage == "S15":
            (docs / "pr.md").write_text(self.store.read_artifact("pull_request")["body"], encoding="utf-8")


async def run_delivery_phase(delivery: Delivery, reviewer, store: RunStore, budget_usd: float = 5.0):
    from ..gates import RecordingGates
    from ..scheduler import Scheduler

    state = store.load_state()
    plan = delivery_plan(store.run_id, state.get("work_type", "new_development"), delivery.ws.topic, budget_usd)
    started = time.monotonic()
    from platform_core.run_control import stop_requested_for

    result = await Scheduler(plan, delivery.router(), RecordingGates(reviewer, store), store=store, max_parallel=2, resume=True, stop_requested=stop_requested_for(store), 
                             on_stage_approved=delivery.on_stage_approved).run()
    store.update_state(delivery_seconds=round(time.monotonic() - started, 1))
    return result
