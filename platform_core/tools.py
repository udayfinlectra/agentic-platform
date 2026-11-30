"""Run external tools for delivery stages: scanners, pytest, docker. Nothing is installed here.

- A tool that is not installed is reported as status "not_run" with the reason; never faked as passing.
- Commands run with a time limit and an environment stripped of secrets (keys, tokens, passwords).
"""

from __future__ import annotations

import configparser
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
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


TOOLS_CONFIG = Path(__file__).resolve().parents[1] / "config" / "delivery.yaml"


def tools_venv() -> Path | None:
    """The separate venv for Python scanners (scripts/install-tools.ps1), from config/delivery.yaml -> tools.venv."""
    try:
        import yaml

        venv = (yaml.safe_load(TOOLS_CONFIG.read_text(encoding="utf-8")) or {}).get("tools", {}).get("venv")
    except (OSError, ValueError):
        return None
    return Path(venv) if venv else None


def find_tool(exe: str) -> str | None:
    """Full path of a tool on PATH or in the tools venv; None when it is not installed."""
    found = shutil.which(exe)
    if found:
        return found
    venv = tools_venv()
    if venv:
        for candidate in (venv / "Scripts" / f"{exe}.exe", venv / "bin" / exe):
            if candidate.exists():
                return str(candidate)
    return None


# Tools whose Windows launcher would pick up the wrong Python; run as a module of the tools venv instead.
VENV_MODULES = {"checkov": "checkov.main"}


def tool_command(exe: str) -> list[str] | None:
    """The command prefix that runs a tool, or None when it is not installed."""
    venv = tools_venv()
    if exe in VENV_MODULES and venv:
        python = next((p for p in (venv / "Scripts" / "python.exe", venv / "bin" / "python") if p.exists()), None)
        if python and any((venv / lib / "site-packages" / exe).is_dir() for lib in ("Lib", *(f"lib/python3.{m}" for m in range(10, 16)))):
            return [str(python), "-m", VENV_MODULES[exe]]
    found = find_tool(exe)
    return [found] if found else None


def _available(exe: str, module: str | None = None) -> list[str] | None:
    if module and importlib.util.find_spec(module):
        return [sys.executable, "-m", module]
    return tool_command(exe)


def scan_bandit(repo: Path, runner: Runner = default_runner, tests: Sequence[str] | None = None) -> ScanResult:
    """bandit on the repository, without its test folders (`tests`: the layout's, from governance.layout.pytest_setup;
    default tests/) and the virtual environment."""
    base = _available("bandit", "bandit")
    if not base:
        return ScanResult("bandit", "not_run", detail="bandit is not installed")
    skip = [f"./{t.strip('/')}" for t in (tests or ["tests"]) if t.strip("/") not in ("", ".")]
    res = runner([*base, "-r", ".", "-f", "json", "-q", "-x", ",".join([*skip, "./.venv"])], repo, 300)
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


def run_scanners(repo: Path, runner: Runner = default_runner, tests: Sequence[str] | None = None) -> list[ScanResult]:
    """Every scanner; `tests` are the test folders bandit leaves out."""
    return [scan_bandit(repo, runner, tests) if scanner is scan_bandit else scanner(repo, runner) for scanner in SCANNERS]


APP_PYTEST_INI = Path(__file__).resolve().parents[1] / "config" / "app-pytest.ini"
PYTEST_CONFIGS = (("pytest.ini", None), ("pyproject.toml", "[tool.pytest.ini_options]"), ("tox.ini", "[pytest]"),
                  ("setup.cfg", "[tool:pytest]"))


def app_pytest_config(repo: Path) -> Path:
    """The application's own pytest configuration, else the platform's default for applications (config/app-pytest.ini)."""
    for name, section in PYTEST_CONFIGS:
        path = Path(repo) / name
        if path.is_file() and (section is None or section in path.read_text(encoding="utf-8", errors="ignore")):
            return path
    return APP_PYTEST_INI


def configured_pythonpath(config: Path) -> list[str]:
    """The pythonpath entries of a pytest configuration file, absolute (pytest resolves them against the file's folder)."""
    try:
        if config.name == "pyproject.toml":
            import tomllib

            tool = tomllib.loads(config.read_text(encoding="utf-8")).get("tool", {}).get("pytest", {})
            value = tool.get("ini_options", {}).get("pythonpath", tool.get("pythonpath", []))
        else:
            parser = configparser.ConfigParser(interpolation=None)
            parser.read(config, encoding="utf-8")
            value = parser.get("tool:pytest" if config.name == "setup.cfg" else "pytest", "pythonpath", fallback="")
    except (OSError, ValueError, configparser.Error):
        return []
    entries = shlex.split(value) if isinstance(value, str) else [str(v) for v in value or []]
    return [(config.parent / e).resolve().as_posix() for e in entries]


def pytest_command(repo: Path, *args: str, pythonpath: Sequence[str] = ()) -> list[str]:
    """pytest for the application in `repo`, rooted there and with the application's configuration. Without --rootdir and -c
    pytest walks up from the tests and takes the first configuration it finds, e.g. the platform's own pyproject.toml when the
    application sits inside the platform folder. importlib mode: generated test folders are per component (hyphenated names,
    repeated file names).

    `pythonpath` (folders relative to `repo`, e.g. modules/gateway/src) is given to pytest as `-o pythonpath=...`: absolute,
    forward slashes, shell-quoted (pytest splits the value with shlex, so a folder with spaces stays one entry). The override
    replaces the configuration's own pythonpath, so the application's own entries are kept in front."""
    root = Path(repo).resolve()
    config = app_pytest_config(repo)
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--import-mode=importlib", f"--rootdir={root}",
           "-c", str(config.resolve())]
    if pythonpath:
        own = configured_pythonpath(config) if config != APP_PYTEST_INI else []
        paths = list(dict.fromkeys([*own, *((root / p).resolve().as_posix() for p in pythonpath)]))
        cmd += ["-o", "pythonpath=" + " ".join(shlex.quote(p) for p in paths)]
    return [*cmd, *args]


def run_pytest(repo: Path, runner: Runner = default_runner, timeout: int = 900,
               setup: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """Run the application's tests in a separate process; parse the JUnit XML report.

    `setup` is governance.layout.pytest_setup(...) for the repository's layout: the test folders to collect (default tests/),
    the pythonpath (only passed on when it has more than the repository root, which `python -m` already puts on sys.path) and
    the folders to measure coverage on (default backend/; an empty list measures none). Without it, or for the platform's
    default layout, the command is the one the platform has always run."""
    setup = setup or {}
    report = repo / ".pytest-report.xml"
    pythonpath = list(setup.get("pythonpath") or [])
    if all(p in ("", ".") for p in pythonpath):
        pythonpath = []
    cmd = pytest_command(repo, f"--junitxml={report}", *(setup.get("tests") or ["tests"]), pythonpath=pythonpath)
    coverage = list(setup["coverage"]) if "coverage" in setup else ["backend"]
    if coverage and importlib.util.find_spec("pytest_cov"):
        cmd += [*(f"--cov={c}" for c in coverage), "--cov-report=json:.coverage.json"]
    res = runner(cmd, repo, timeout)
    summary: dict[str, Any] = {"exit_code": res.code, "timed_out": res.timed_out, "tests": 0, "failures": 0, "errors": 0,
                               "skipped": 0, "failed_tests": [], "failure_details": [], "coverage_percent": None,
                               "output_tail": (res.stdout + res.stderr)[-4000:]}
    if report.exists():
        import xml.etree.ElementTree as ET

        root = ET.parse(report).getroot()
        suites = root.findall("testsuite") if root.tag == "testsuites" else [root]
        for s in suites:
            for key in ("tests", "failures", "errors", "skipped"):
                summary[key] += int(s.get(key, 0))
            for case in s.iter("testcase"):
                bad = case.find("failure") if case.find("failure") is not None else case.find("error")
                if bad is not None:
                    name = f"{case.get('classname')}::{case.get('name')}"
                    summary["failed_tests"].append(name)
                    if len(summary["failure_details"]) < 40:  # what the bug-fix agent reads: message and the end of the traceback
                        text = f"{bad.get('message', '')}\n{(bad.text or '')[-1500:]}"
                        summary["failure_details"].append({"test": name, "message": text.strip()[:2000]})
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


def scan_trivy(target: str, runner: Runner = default_runner, cwd: Path | None = None, mode: str = "image") -> ScanResult:
    """trivy vulnerability scan (HIGH/CRITICAL, fixable only). mode "image" scans a built image, "fs" a source tree."""
    base = _available("trivy")
    if not base:
        return ScanResult("trivy", "not_run", detail="trivy is not installed (scripts/install-tools.ps1 -Only trivy)")
    res = runner([*base, mode, "--quiet", "--format", "json", "--severity", "HIGH,CRITICAL", "--ignore-unfixed", target],
                 cwd or Path.cwd(), 900)
    try:
        data = json.loads(res.stdout or "{}")
    except ValueError:
        return ScanResult("trivy", "error", detail=(res.stderr or res.stdout)[:300])
    sev = {"CRITICAL": "critical", "HIGH": "major"}
    findings = [{"severity": sev.get(v.get("Severity", ""), "minor"), "category": "security", "file": r.get("Target", target), "line": 0,
                 "issue": f"{v.get('VulnerabilityID')} in {v.get('PkgName')} {v.get('InstalledVersion')}",
                 "suggestion": f"upgrade to {v.get('FixedVersion')}" if v.get("FixedVersion") else "", "requirement_ids": []}
                for r in data.get("Results", []) or [] for v in r.get("Vulnerabilities", []) or []]
    return ScanResult("trivy", "findings" if findings else "ok", findings)


def k6_script(base_url: str, paths: list[str], targets: list[dict[str, Any]], vus: int = 10, duration: str = "30s") -> str:
    """A k6 load script for the GET endpoints, with thresholds from the performance NFRs (p95 latency, error rate).
    Targets are dicts with `metric` text such as "p95 < 300 ms"; the strictest latency found becomes the threshold."""
    p95 = [int(m.group(1)) for t in targets if (m := re.search(r"p9[59]\D{0,30}?(\d+)\s*ms", t.get("metric", ""), re.IGNORECASE))]
    thresholds = {"http_req_failed": ["rate<0.01"], "http_req_duration": [f"p(95)<{min(p95) if p95 else 500}"]}
    urls = json.dumps([base_url.rstrip("/") + p for p in (paths or ["/health"])])
    lines = [
        "import http from 'k6/http';",
        "import { check, sleep } from 'k6';",
        "",
        f"export const options = {{ vus: {vus}, duration: '{duration}', thresholds: {json.dumps(thresholds)} }};",
        f"const urls = {urls};",
        "",
        "export default function () {",
        "  for (const url of urls) {",
        "    const res = http.get(url);",
        "    check(res, { 'status < 500': (r) => r.status < 500 });",
        "  }",
        "  sleep(1);",
        "}",
    ]
    return "\n".join(lines) + "\n"


def run_k6(script: str, workdir: Path, runner: Runner = default_runner) -> ScanResult:
    """Run a k6 script; thresholds failing makes k6 exit 99 -> findings."""
    base = _available("k6")
    if not base:
        return ScanResult("k6", "not_run", detail="k6 is not installed (scripts/install-tools.ps1 -Only k6)")
    workdir.mkdir(parents=True, exist_ok=True)
    path = workdir / "load.js"
    summary = workdir / "k6-summary.json"
    path.write_text(script, encoding="utf-8")
    res = runner([*base, "run", "--quiet", f"--summary-export={summary}", str(path)], workdir, 600)
    metrics: dict[str, Any] = {}
    if summary.exists():
        data = json.loads(summary.read_text(encoding="utf-8"))
        dur = data.get("metrics", {}).get("http_req_duration", {})
        metrics = {"p95_ms": dur.get("p(95)"), "avg_ms": dur.get("avg"),
                   "error_rate": data.get("metrics", {}).get("http_req_failed", {}).get("value")}
    if res.code == 0:
        return ScanResult("k6", "ok", detail=json.dumps(metrics))
    if res.code == 99:
        return ScanResult("k6", "findings", [{"severity": "major", "category": "performance", "file": "load.js", "line": 0,
                                              "issue": f"performance thresholds not met: {metrics}", "suggestion": "", "requirement_ids": []}],
                          detail=json.dumps(metrics))
    return ScanResult("k6", "error", detail=(res.stderr or res.stdout)[-500:])
