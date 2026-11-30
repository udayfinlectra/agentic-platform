"""W6 CI/CD checks C01–C08 for GitHub Actions workflows written by the agent (blueprint §10). No LLM.

C01 bundle        contract, file scope .github/workflows/**, secrets, size (shared K01–K06)
C02 valid         every workflow is YAML with `on` and `jobs`
C03 triggers      runs on pull requests (to development when branches are filtered)
C04 coverage      across the workflows: lint, tests, container build, security scan
C05 no keys       credentials only as ${{ secrets.NAME }}; no literal keys, no `docker login -p`
C06 no deploy     workflows build and check; they do not deploy or publish (no terraform apply, docker push, ssh, kubectl)
C07 pinned        every `uses:` names a version tag or commit SHA (not a branch, not missing)
C08 permissions   top-level `permissions:` is least privilege (no write-all); no pull_request_target

A repository layout whose release.workflows is false (modular-monorepo: agents never change .github/) gets no workflows at
all: workflows_allowed(layout) is False and check_workflows fails C01 for any bundle.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

from . import layout as L
from .code_checks import check_bundle
from .urs_checks import CheckResult, failures

NEEDS = {
    "lint": re.compile(r"\b(ruff|flake8|pylint|eslint)\b"),
    "tests": re.compile(r"\bpytest\b|\bnpm (run )?test\b"),
    "container build": re.compile(r"docker build|docker compose build|docker/build-push-action"),
    "security scan": re.compile(r"\b(bandit|gitleaks|trivy|semgrep|pip-audit|codeql)\b"),
}
DEPLOY = re.compile(r"terraform\s+apply|docker\s+push|\bpush:\s*true\b|\bssh\s|kubectl\s+apply|helm\s+(upgrade|install)")
WORKFLOWS_DIR = ".github/workflows/"  # where GitHub reads workflows; not a layout choice, but a layout may forbid it
SECRET_LITERAL = re.compile(r"(?i)(password|token|secret|api[_-]?key)\s*:\s*['\"]?(?!\$\{\{)[A-Za-z0-9_\-]{8,}")


def _r(cid: str, name: str, problems: list[str]) -> CheckResult:
    return CheckResult(cid, name, not problems, tuple(problems))


def _triggers(doc: dict[Any, Any]) -> Any:
    return doc.get("on", doc.get(True))  # PyYAML reads a bare `on:` key as True


def _steps(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for job in (doc.get("jobs") or {}).values() if isinstance(job, dict) for s in job.get("steps", []) if isinstance(s, dict)]


def workflows_allowed(layout: dict[str, Any] | None = None) -> bool:
    """Whether agents may write CI/CD workflows in a repository with this layout (release.workflows; no layout, or one
    without it: the default profile's)."""
    spec = (layout or {}).get("release") or {}
    return bool(spec["workflows"] if "workflows" in spec else L.load_profile(L.DEFAULT)["release"]["workflows"])


def check_workflows(bundle: dict[str, Any], integration_branch: str = "development",
                    layout: dict[str, Any] | None = None) -> list[CheckResult]:
    if not workflows_allowed(layout):
        name = (layout or {}).get("name", "")
        return [_r("C01", "bundle", [f"the repository layout {name} does not allow CI/CD workflows: agents never change .github/ there"])]
    base = check_bundle(bundle, [f"{WORKFLOWS_DIR}**"])
    results = [_r("C01", "bundle", failures(base))]
    if not base[0].ok:
        return results
    files = [f for f in bundle["files"] if f["path"].endswith((".yml", ".yaml"))]
    docs, problems = {}, [] if files else ["no workflow files"]
    for f in files:
        try:
            doc = yaml.safe_load(f["content"])
        except yaml.YAMLError as exc:
            problems.append(f"{f['path']} is not valid YAML: {str(exc).splitlines()[0]}")
            continue
        if not isinstance(doc, dict) or _triggers(doc) is None or not doc.get("jobs"):
            problems.append(f"{f['path']} needs `on` and `jobs`")
            continue
        docs[f["path"]] = doc
    results.append(_r("C02", "valid", problems))

    problems = []
    on_pr = False
    for path, doc in docs.items():
        trig = _triggers(doc)
        events = [trig] if isinstance(trig, str) else list(trig or [])
        if "pull_request" in events:
            on_pr = True
            spec = trig.get("pull_request") if isinstance(trig, dict) else None
            branches = (spec or {}).get("branches") if isinstance(spec, dict) else None
            if branches and integration_branch not in branches:
                problems.append(f"{path} filters pull_request branches but leaves out {integration_branch}")
    if docs and not on_pr:
        problems.append("no workflow runs on pull_request")
    results.append(_r("C03", "triggers", problems))

    text = "\n".join(f["content"] for f in files)
    results.append(_r("C04", "coverage", [f"no workflow step does {need}" for need, pat in NEEDS.items() if not pat.search(text)]))

    problems = [f"{f['path']} writes a credential as a literal" for f in files if SECRET_LITERAL.search(f["content"])]
    problems += [f"{f['path']} passes a password on the docker login command line" for f in files
                 if re.search(r"docker login[^\n]*\s-p\s", f["content"])]
    results.append(_r("C05", "no keys", problems))
    results.append(_r("C06", "no deploy", [f"{f['path']} deploys or publishes ({m.group(0).strip()})" for f in files
                                          for m in [DEPLOY.search(f["content"])] if m]))

    problems = []
    for path, doc in docs.items():
        for step in _steps(doc):
            uses = step.get("uses")
            if not uses or uses.startswith(("./", "docker://")):
                continue
            ref = uses.partition("@")[2]
            if not ref:
                problems.append(f"{path}: {uses} has no version")
            elif ref in {"main", "master", "latest", "HEAD", "dev"} or not re.fullmatch(r"v\d+(\.\d+){0,2}|[0-9a-f]{40}", ref):
                problems.append(f"{path}: {uses} is not pinned to a version tag or commit SHA")
    results.append(_r("C07", "pinned", problems))

    problems = []
    for path, doc in docs.items():
        perms = doc.get("permissions")
        if perms is None:
            problems.append(f"{path} has no top-level permissions (set contents: read)")
        elif perms == "write-all" or (isinstance(perms, dict) and perms.get("contents") == "write"):
            problems.append(f"{path} grants write permissions; CI only needs contents: read")
        trig = _triggers(doc)
        if (isinstance(trig, (dict, list)) and "pull_request_target" in trig) or trig == "pull_request_target":
            problems.append(f"{path} uses pull_request_target (runs untrusted code with secrets)")
    results.append(_r("C08", "permissions", problems))
    return results
