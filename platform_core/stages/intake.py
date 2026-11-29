"""Stage S1: Intake + context (blueprint §6), gate G-INTAKE. Nothing touches git before G-INTAKE is approved.

1. inspect_repo(): deterministic facts — branches, file tree, detected routes, project memory, open hot-fix back-merges
2. A11 work-classification: work type, branch name, scope, affected modules, risks, questions
   A13 codebase-mapping (only when the repo has code): modules, conventions, risks
3. checks N01–N06: work type allowed for the repo; branch name valid and free; affected modules exist; no overlapping
   branch unacknowledged; bug/hot fix need an existing repo
4. G-INTAKE: the tech lead may correct work_type / name (decision.data); the approved intake sets the run's work type and
   topic branch, and context.md becomes the context of the design or fix stages
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

from governance.git_naming import WORK_TYPES, GitRules, slugify, topic_branch
from governance.urs_checks import CheckResult, failures

from ..gates import GateDecision
from ..memory import read_memory
from ..runstore import RunStore
from ..scheduler import TaskContext, TaskOutcome
from ..skills import SkillCatalog
from .base import SkillRunner, StageFailed
from .callers import AgentCaller

INTAKE, CONTEXT = "a11-intake", "a13-context"
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".agentic", ".terraform", "dist", "build", ".pytest_cache"}
ROUTE = re.compile(r"@(?:app|router|\w+_router)\.(get|post|put|patch|delete)\(\s*['\"]([^'\"]+)", re.IGNORECASE)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def inspect_repo(repo: str | Path | None, rules: GitRules | None = None, max_files: int = 400) -> dict[str, Any]:
    """Facts about the target repository. Reads only; never writes."""
    rules = rules or GitRules.load()
    if not repo or not Path(repo).exists():
        return {"exists": False, "is_git": False, "branches": [], "files": [], "file_count": 0, "languages": {}, "routes": [],
                "memory": {"files": []}, "open_hotfix_backmerges": []}
    root = Path(repo)
    is_git = (root / ".git").exists()
    files: list[str] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts) or not path.is_file():
            continue
        files.append(str(rel).replace("\\", "/"))
    langs = Counter(Path(f).suffix.lower() for f in files if Path(f).suffix)
    routes = []
    for f in files:
        if f.endswith(".py") and len(routes) < 200:
            text = (root / f).read_text(encoding="utf-8", errors="ignore")
            routes += [{"method": m.upper(), "path": p, "file": f} for m, p in ROUTE.findall(text)]
    branches = sorted(b for b in _git(root, "branch", "--format=%(refname:short)").splitlines() if b) if is_git else []
    memory = read_memory(root)
    open_backmerges = []
    for hf in (memory.get("state") or {}).get("open_hotfix_backmerges", []):
        merged = is_git and subprocess.run(["git", "merge-base", "--is-ancestor", hf, rules.integration], cwd=root,
                                           capture_output=True, check=False).returncode == 0
        if hf in branches and not merged:
            open_backmerges.append(hf)
    product = [f for f in files if not f.startswith(("docs/", ".github/")) and f not in ("README.md", ".gitignore", "pytest.ini")]
    return {"exists": True, "is_git": is_git, "branches": branches, "files": files[:max_files], "file_count": len(files),
            "product_files": len(product), "languages": dict(langs.most_common(8)), "routes": routes, "memory": memory,
            "open_hotfix_backmerges": open_backmerges}


def overlapping(branches: list[str], branch: str, rules: GitRules) -> list[str]:
    """Existing topic branches whose name shares at least two words with the proposed one (or is the same)."""
    words = set(branch.split("/", 1)[-1].split("-"))
    out = []
    for b in branches:
        if "/" not in b or rules.task_separator in b:
            continue
        other = set(b.split("/", 1)[-1].split("-"))
        if b == branch or len(words & other) >= 2:
            out.append(b)
    return out


def check_intake(intake: dict[str, Any], facts: dict[str, Any], rules: GitRules, branch: str) -> list[CheckResult]:
    results = []

    def add(cid: str, name: str, problems: list[str]) -> None:
        results.append(CheckResult(cid, name, not problems, problems))

    wt = intake["work_type"]
    problems = []
    if wt not in WORK_TYPES:
        problems.append(f"unknown work type {wt}")
    if wt == "new_development" and facts.get("product_files", 0) > 0:
        problems.append(f"new_development on a repository that already has {facts['product_files']} product files; use enhancement")
    if wt in ("enhancement", "bug_fix", "hot_fix") and not facts["exists"]:
        problems.append(f"{wt} needs an existing repository")
    add("N01", "work type fits the repository", problems)
    problems = [] if re.fullmatch(rules.name_pattern, branch.split("/", 1)[-1]) and len(branch.split("/", 1)[-1]) <= rules.name_max_length \
        else [f"branch name {branch!r} breaks the naming rules"]
    add("N02", "branch name", problems)
    add("N03", "branch is free", [f"branch {branch} already exists"] if branch in facts["branches"] and wt != "new_development" else [])
    known = set(facts["files"])
    missing = [m for m in intake["affected_modules"] if not any(f == m or f.startswith(m.rstrip("/") + "/") for f in known)]
    add("N04", "affected modules exist", [f"{m} is not in the repository" for m in missing] if facts["exists"] else [])
    overlaps = [b for b in overlapping(facts["branches"], branch, rules) if b != branch]
    acknowledged = " ".join(intake["risks"]).lower()
    add("N05", "overlap scan", [f"{b} may already cover this need; mention it in risks" for b in overlaps if b.lower() not in acknowledged])
    add("N06", "hot-fix back-merges", [])  # informational; shown at the gate, never blocking
    return results


def context_text(intake: dict[str, Any]) -> str:
    """The context the URS / bug investigation stages receive."""
    ctx = intake.get("context") or {}
    lines = [f"Work type: {intake['work_type']}; branch {intake['topic_branch']}.", intake["summary"], "",
             "In scope: " + "; ".join(intake["scope_in"]), "Out of scope: " + "; ".join(intake["scope_out"])]
    if intake["affected_modules"]:
        lines.append("Affected modules: " + ", ".join(intake["affected_modules"]))
    if ctx:
        lines += ["", "Existing system: " + ctx.get("overview", "")]
        lines += [f"- {m['path']}: {m['purpose']}" for m in ctx.get("modules", [])]
        if ctx.get("conventions"):
            lines.append("Conventions: " + "; ".join(ctx["conventions"]))
    if intake["work_type"] == "enhancement":
        lines += ["", ("This is an enhancement of an existing product: describe only the new or changed behaviour; "
                  "do not restate requirements the product already meets.")]
    return "\n".join(lines)


def render_markdown(intake: dict[str, Any]) -> str:
    ctx = intake.get("context") or {}
    out = [f"# Intake: {intake['name']}", "", f"- Work type: **{intake['work_type']}**", f"- Topic branch: `{intake['topic_branch']}`",
           f"- Base: `{intake['base_branch']}` · PR into `{intake['pr_into']}`", "", intake["summary"], "", "## Scope", "",
           *(f"- in: {s}" for s in intake["scope_in"]), *(f"- out: {s}" for s in intake["scope_out"]), "", "## Affected modules", "",
           *(f"- `{m}`" for m in intake["affected_modules"] or ["(none: new product)"]), "", "## Risks", "", *(f"- {r}" for r in intake["risks"] or ["-"]),
           "", "## Questions", "", *(f"- {q}" for q in intake["questions"] or ["-"])]
    if intake.get("open_hotfix_backmerges"):
        out += ["", "## Open hot-fix back-merges (merge into development by hand)", "", *(f"- `{b}`" for b in intake["open_hotfix_backmerges"])]
    if ctx:
        out += ["", "## Context", "", ctx.get("overview", ""), "", *(f"- `{m['path']}`: {m['purpose']} ({m['relevance']})" for m in ctx["modules"]),
                "", "Conventions: " + "; ".join(ctx.get("conventions", []))]
    return "\n".join(out) + "\n"


class IntakeStage(SkillRunner):
    def __init__(self, caller: AgentCaller, catalog: SkillCatalog | None = None, rules: GitRules | None = None, max_attempts: int = 2):
        super().__init__(caller, catalog)
        self.rules = rules or GitRules.load()
        self.max_attempts = max_attempts

    def _facts_for_llm(self, facts: dict[str, Any]) -> dict[str, Any]:
        mem = facts["memory"]
        return {"repository_exists": facts["exists"], "branches": facts["branches"], "file_count": facts["file_count"],
                "files": facts["files"][:300], "languages": facts["languages"], "routes": facts["routes"][:100],
                "memory": {k: v for k, v in mem.items() if k in ("files", "project", "modules", "state")},
                "open_hotfix_backmerges": facts["open_hotfix_backmerges"]}

    async def run(self, need: str, facts: dict[str, Any], *, hint: str = "", name: str = "", feedback: str | None = None,
                  run_id: str | None = None) -> tuple[dict[str, Any], int, float, list[str]]:
        calls: list[str] = []
        cost, problems = 0.0, feedback
        base = f"<need>\n{need}\n</need>\n\n<repository_facts>\n{json.dumps(self._facts_for_llm(facts), ensure_ascii=False, indent=1)}\n</repository_facts>"
        if hint:
            base += f"\n\n<work_type_hint>{hint}</work_type_hint>"
        context: dict[str, Any] | None = None
        if facts.get("product_files"):
            context, c = await self.run_skill(CONTEXT, "codebase-mapping", base, run_id, calls)
            cost += c
        for attempt in range(1, self.max_attempts + 1):
            candidates = overlapping(facts["branches"], "x/" + slugify(name or need, 60), self.rules)
            user = base + f"\n\n<overlapping_branches>\n{json.dumps(candidates)}\n</overlapping_branches>"
            if problems:
                user += f"\n\n<review_feedback>\n{problems}\n</review_feedback>"
            cls, c = await self.run_skill(INTAKE, "work-classification", user, run_id, calls)
            cost += c
            if hint and hint in WORK_TYPES:
                cls = {**cls, "work_type": hint}  # the requester's explicit work type wins; the agent still scopes it
            intake = self.assemble(cls, context, facts, name)
            failed = failures(check_intake(intake, facts, self.rules, intake["topic_branch"]))
            if not failed:
                return intake, attempt, round(cost, 6), calls
            problems = "The automated intake checks failed:\n- " + "\n- ".join(failed)
        raise StageFailed(f"Intake not accepted after {self.max_attempts} attempts (E2). Last problems:\n{problems}")

    def assemble(self, cls: dict[str, Any], context: dict[str, Any] | None, facts: dict[str, Any], name: str = "") -> dict[str, Any]:
        wt = cls["work_type"]
        branch = topic_branch(self.rules, wt, name or cls["name"])
        base = self.rules.base_branch.get(wt, self.rules.base_branch.get("default", self.rules.integration))
        return {**cls, "name": slugify(name or cls["name"], self.rules.name_max_length), "topic_branch": branch, "base_branch": base,
                "pr_into": self.rules.pr_into.get(wt, self.rules.pr_into.get("default", self.rules.integration)),
                "context": context, "open_hotfix_backmerges": facts["open_hotfix_backmerges"],
                "has_current_architecture": "architecture" in facts["memory"]}


def intake_executor(stage: IntakeStage, store: RunStore, need: str, repo: str | Path | None, hint: str = "", name: str = ""):
    async def execute(ctx: TaskContext) -> TaskOutcome:
        facts = inspect_repo(repo, stage.rules)
        store.write_artifact("repo_facts", {k: v for k, v in facts.items() if k != "memory"} | {"memory_files": facts["memory"]["files"]})
        if facts["memory"].get("architecture"):
            store.write_artifact("current_architecture", facts["memory"]["architecture"])
        intake, attempts, cost, _ = await stage.run(need, facts, hint=hint, name=name, feedback=ctx.feedback, run_id=ctx.run_id)
        flag = f"; OPEN hot-fix back-merges: {', '.join(intake['open_hotfix_backmerges'])}" if intake["open_hotfix_backmerges"] else ""
        return TaskOutcome(cost_usd=cost, artifacts={"intake": intake}, summary=(
            f"{intake['work_type']} on {intake['topic_branch']} (from {intake['base_branch']}); {len(intake['affected_modules'])} affected "
            f"modules, {len(intake['questions'])} question(s); attempts: {attempts}{flag}"))
    return execute


def finalize_on_approval(store: RunStore, rules: GitRules | None = None):
    """G-INTAKE: decision.data may correct work_type and name; writes intake_approved, intake.md, context.md and sets the run state."""
    rules = rules or GitRules.load()

    def finalize(stage: str, decision: GateDecision | None) -> None:
        if stage != "S1" or decision is None:
            return
        intake = dict(store.read_artifact("intake"))
        wt = decision.data.get("work_type") or intake["work_type"]
        if wt not in WORK_TYPES:
            raise ValueError(f"G-INTAKE: unknown work type {wt!r}")
        name = decision.data.get("name") or intake["name"]
        if wt != intake["work_type"] or name != intake["name"]:
            intake.update(work_type=wt, name=slugify(name, rules.name_max_length), topic_branch=topic_branch(rules, wt, name),
                          base_branch=rules.base_branch.get(wt, rules.base_branch.get("default")),
                          pr_into=rules.pr_into.get(wt, rules.pr_into.get("default")))
        intake["approved_by"] = decision.reviewer
        store.write_artifact("intake_approved", intake)
        store.update_state(work_type=intake["work_type"], topic_branch=intake["topic_branch"])
        docs = store.path / "docs"
        docs.mkdir(exist_ok=True)
        (docs / "intake.md").write_text(render_markdown(intake), encoding="utf-8")
        (docs / "context.md").write_text(context_text(intake) + "\n", encoding="utf-8")
        memory = store.path / "memory"
        memory.mkdir(exist_ok=True)
        (memory / "S1-intake.md").write_text(f"# S1 Intake\n\n- work type: {intake['work_type']}\n- branch: {intake['topic_branch']}\n"
                                             f"- approved by: {decision.reviewer}\n- comment: {decision.comment or '-'}\n", encoding="utf-8")
    return finalize
