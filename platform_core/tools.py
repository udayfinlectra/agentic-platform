"""Run external tools for delivery stages: scanners, pytest, docker. Nothing is installed here.

- A tool that is not installed is reported as status "not_run" with the reason; never faked as passing.
- Commands run with a time limit and an environment stripped of secrets (keys, tokens, passwords).
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)", re.IGNORECASE)


@dataclass(frozen=True)
class CommandResult:
    code: int
    stdout: str
    stderr: str
    timed_out: bool = False


Runner = Callable[[list[str], Path, int], CommandResult]


def safe_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not SECRET_ENV.search(k)}
    env.update(extra or {})
    return env


def run(cmd: list[str], cwd: Path, timeout: int = 600, extra_env: dict[str, str] | None = None) -> CommandResult:
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=safe_env(extra_env), check=False)
    except subprocess.TimeoutExpired as exc:
        return CommandResult(124, exc.stdout or "", exc.stderr or "", timed_out=True)
    except FileNotFoundError as exc:
        return CommandResult(127, "", str(exc))
    return CommandResult(proc.returncode, proc.stdout, proc.stderr)


def default_runner(cmd: list[str], cwd: Path, timeout: int) -> CommandResult:
    return run(cmd, cwd, timeout)


@dataclass
class ScanResult:
    tool: str
    status: str  # ok | findings | not_run | error
    findings: list[dict[str, Any]] = field(default_factory=list)
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _available(exe: str, module: str | None = None) -> list[str] | None:
    if module and importlib.util.find_spec(module):
        return [sys.executable, "-m", module]
    path = shutil.which(exe)
    return [path] if path else None


def scan_bandit(repo: Path, runner: Runner = default_runner) -> ScanResult:
    base = _available("bandit", "bandit")
    if not base:
        return ScanResult("bandit", "not_run", detail="bandit is not installed")
    res = runner([*base, "-r", ".", "-f", "json", "-q", "-x", "./tests,./.venv"], repo, 300)
    try:
        data = json.loads(res.stdout or "{}")
    except ValueError:
        return ScanResult("bandit", "error", detail=(res.stderr or res.stdout)[:300])
    sev = {"HIGH": "critical", "MEDIUM": "major", "LOW": "minor"}
    findings = [{"severity": sev.get(r["issue_severity"], "minor"), "category": "security", "file": r["filename"].lstrip("./"),
                 "line": r["line_number"], "issue": r["issue_text"], "suggestion": r.get("more_info", ""), "requirement_ids": []}
                for r in data.get("results", [])]
    return ScanResult("bandit", "findings" if findings else "ok", findings)


def scan_gitleaks(repo: Path, runner: Runner = default_runner) -> ScanResult:
    base = _available("gitleaks")
    if not base:
        return ScanResult("gitleaks", "not_run", detail="gitleaks is not installed")
    res = runner([*base, "detect", "--no-banner", "--report-format", "json", "--report-path", "-"], repo, 300)
    try:
        data = json.loads(res.stdout or "[]")
    except ValueError:
        return ScanResult("gitleaks", "error", detail=(res.stderr or res.stdout)[:300])
    findings = [{"severity": "critical", "category": "security", "file": r.get("File", ""), "line": r.get("StartLine", 0),
                 "issue": f"secret detected ({r.get('RuleID', 'rule')})", "suggestion": "remove it and rotate the credential",
                 "requirement_ids": []} for r in data]
    return ScanResult("gitleaks", "findings" if findings else "ok", findings)


def scan_semgrep(repo: Path, runner: Runner = default_runner) -> ScanResult:
    base = _available("semgrep")
    if not base:
        return ScanResult("semgrep", "not_run", detail="semgrep is not installed")
    res = runner([*base, "--config", "p/owasp-top-ten", "--json", "--quiet", "."], repo, 600)
    try:
        data = json.loads(res.stdout or "{}")
    except ValueError:
        return ScanResult("semgrep", "error", detail=(res.stderr or res.stdout)[:300])
    sev = {"ERROR": "critical", "WARNING": "major", "INFO": "minor"}
    findings = [{"severity": sev.get(r.get("extra", {}).get("severity", "INFO"), "minor"), "category": "security",
                 "file": r.get("path", ""), "line": r.get("start", {}).get("line", 0), "issue": r.get("extra", {}).get("message", ""),
                 "suggestion": "", "requirement_ids": []} for r in data.get("results", [])]
    return ScanResult("semgrep", "findings" if findings else "ok", findings)


SCANNERS = (scan_bandit, scan_semgrep, scan_gitleaks)


def run_scanners(repo: Path, runner: Runner = default_runner) -> list[ScanResult]:
    return [scanner(repo, runner) for scanner in SCANNERS]


def run_pytest(repo: Path, runner: Runner = default_runner, timeout: int = 900) -> dict[str, Any]:
    """Run the project's tests in a separate process; parse the JUnit XML report."""
    report = repo / ".pytest-report.xml"
    # importlib mode: generated test folders are per component (hyphenated names, repeated file names)
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--import-mode=importlib", f"--junitxml={report}", "tests"]
    if importlib.util.find_spec("pytest_cov"):
        cmd += ["--cov=backend", "--cov-report=json:.coverage.json"]
    res = runner(cmd, repo, timeout)
    summary: dict[str, Any] = {"exit_code": res.code, "timed_out": res.timed_out, "tests": 0, "failures": 0, "errors": 0,
                               "skipped": 0, "failed_tests": [], "coverage_percent": None, "output_tail": (res.stdout + res.stderr)[-2000:]}
    if report.exists():
        import xml.etree.ElementTree as ET

        root = ET.parse(report).getroot()
        suites = root.findall("testsuite") if root.tag == "testsuites" else [root]
        for s in suites:
            for key in ("tests", "failures", "errors", "skipped"):
                summary[key] += int(s.get(key, 0))
            for case in s.iter("testcase"):
                if case.find("failure") is not None or case.find("error") is not None:
                    summary["failed_tests"].append(f"{case.get('classname')}::{case.get('name')}")
        report.unlink()
    cov = repo / ".coverage.json"
    if cov.exists():
        summary["coverage_percent"] = round(json.loads(cov.read_text(encoding="utf-8"))["totals"]["percent_covered"], 1)
        cov.unlink()
    for leftover in (repo / ".coverage",):
        if leftover.exists():
            leftover.unlink()
    return summary


def docker_available(runner: Runner = default_runner) -> tuple[bool, str]:
    if not shutil.which("docker"):
        return False, "docker is not installed"
    res = runner(["docker", "info", "--format", "{{.ServerVersion}}"], Path.cwd(), 30)
    return (res.code == 0, res.stdout.strip() if res.code == 0 else (res.stderr or res.stdout).strip()[:200])
