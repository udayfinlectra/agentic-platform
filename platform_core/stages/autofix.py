"""Bug-fix agent for what fails after Build (blueprint §9): the test run (S12) and the local run (S14).

One round:
  1. A14 failure-triage reads the failures (test output, or Docker Compose output and the application's logs) with the code
     they point at, and names the cause, the files to change (fix_files) and a fix plan.
  2. A5 (or A7 when only UI files change) scoped-fix changes exactly those files (checks K01–K06, no acceptance or security test
     removed), committed on the fix branch's worktree.
  3. The check runs again. The round is kept when fewer things fail and nothing new fails (or, for a round the reviewer asked
     for, nothing gets worse); otherwise its commit is undone and the next round is told why.
Rounds stop when everything passes or `rounds` are used. The caller decides what happens with the fix branch (merged at the
gate's approval for the test run; merged at once when it makes the local run work).
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from governance import layout as L
from governance.code_checks import check_bundle
from governance.urs_checks import failures

from ..skills import SkillCatalog
from ..workspace import TaskWorktree, Workspace
from .base import SkillRunner
from .bugfix import INVESTIGATOR, fix_agent
from .callers import AgentCaller

IMPORTS = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.MULTILINE)
PROTECTED_TESTS = re.compile(r"^\s*(?:async\s+)?def\s+(test_(?:ac|sec)_\w+)", re.MULTILINE)


@dataclass(frozen=True)
class Check:
    """One run of the check: ok, what fails (comparable between runs), the details for the agents, one line for people."""

    ok: bool
    failing: frozenset[str] = frozenset()
    report: str = ""
    summary: str = ""


@dataclass
class FixRound:
    round: int
    result: str  # kept | reverted | rejected
    summary: str
    fix_files: list[str] = field(default_factory=list)
    agent: str = ""
    commit: str = ""
    failing_before: int = 0
    failing_after: int | None = None

    def line(self) -> str:
        after = "" if self.failing_after is None else f" -> {self.failing_after}"
        return f"round {self.round} {self.result}: {self.summary} ({self.failing_before}{after} failing; {', '.join(self.fix_files)})"


@dataclass
class FixOutcome:
    final: Check
    rounds: list[FixRound]
    cost_usd: float
    calls: list[str]

    def as_dicts(self) -> list[dict[str, Any]]:
        return [asdict(r) for r in self.rounds]


def safe_path(path: str) -> bool:
    p = path.replace("\\", "/")
    return bool(p) and not p.startswith(("/", ".git/", "../")) and ".." not in p.split("/") and ":" not in p and p != ".git"


class AutoFixer(SkillRunner):
    def __init__(self, caller: AgentCaller, workspace: Workspace, catalog: SkillCatalog | None = None, max_code_chars: int = 60_000,
                 layout: dict[str, Any] | None = None, arch: dict[str, Any] | None = None):
        """`layout` and `arch` (the approved architecture) say where the tests and the import roots are; without them, the
        architecture's layout, else the platform's default layout."""
        super().__init__(caller, catalog)
        self.ws, self.max_chars = workspace, max_code_chars
        self.arch = arch
        self.layout = layout or L.of(arch)

    # -- reading the worktree -------------------------------------------------------------------

    def tracked(self, wt: TaskWorktree) -> list[str]:
        return sorted(self.ws.git("ls-files", cwd=wt.path).splitlines())

    @staticmethod
    def named_in(text: str, tracked: list[str]) -> list[str]:
        """Tracked files the failure text mentions (also as container paths like /app/backend/..., or as test ids)."""
        norm = text.replace("\\", "/")
        dotted = {p[:-3].replace("/", "."): p for p in tracked if p.endswith(".py")}
        hits = [p for p in tracked if p in norm]
        hits += [p for d, p in dotted.items() if d in norm and p not in hits]
        return hits

    def import_roots(self, wt: TaskWorktree) -> list[str]:
        """Folders imports start from ("" = the repository root, "modules/gateway/src/", ...): pytest's pythonpath for the
        layout (governance.layout.pytest_setup), the repository root first."""
        setup = L.pytest_setup(self.layout, self.arch, exists=lambda p: (wt.path / p).is_dir())
        roots = ["" if p in ("", ".") else L.norm_dir(p) for p in setup["pythonpath"]]
        return list(dict.fromkeys(["", *roots]))

    def imported_by(self, wt: TaskWorktree, paths: list[str], tracked: list[str]) -> list[str]:
        """Tracked modules the given Python files import (a failing test's code under test), looked up under every import
        root (e.g. `from gateway.service import x` -> modules/gateway/src/gateway/service/x.py or .../service.py)."""
        known = set(tracked)
        roots = self.import_roots(wt)
        out = []
        for p in paths:
            target = wt.path / p
            if not (p.endswith(".py") and target.is_file()):
                continue
            for from_mod, plain_mod in IMPORTS.findall(target.read_text(encoding="utf-8", errors="replace")):
                mod = (from_mod or plain_mod).replace(".", "/")
                for cand in (root + mod + suffix for root in roots for suffix in (".py", "/__init__.py")):
                    if cand in known and cand not in out and cand not in paths:
                        out.append(cand)
        return out

    def read(self, wt: TaskWorktree, paths: list[str]) -> dict[str, str]:
        out, used = {}, 0
        for p in paths:
            target = wt.path / p
            if not target.is_file():
                continue
            text = target.read_text(encoding="utf-8", errors="replace")
            if used + len(text) > self.max_chars:
                continue
            out[p], used = text, used + len(text)
        return out

    def guard_tests(self, wt: TaskWorktree, bundle: dict[str, Any]) -> list[str]:
        """Acceptance and security tests (in the layout's test folders) may be repaired but not removed or renamed."""
        problems = []
        for f in bundle["files"]:
            old = wt.path / f["path"]
            if L.is_test_path(self.layout, f["path"], self.arch) and old.is_file():
                gone = set(PROTECTED_TESTS.findall(old.read_text(encoding="utf-8", errors="replace"))) - set(PROTECTED_TESTS.findall(f["content"]))
                problems += [f"{f['path']}: {name} was removed or renamed; repair it instead" for name in sorted(gone)]
        return problems

    # -- the loop ---------------------------------------------------------------------------------

    async def fix(self, wt: TaskWorktree, check: Callable[[Path], Awaitable[Check]], first: Check, *, kind: str, run_id: str,
                  rounds: int, feedback: str | None = None, context: dict[str, Any] | None = None,
                  always_read: list[str] | None = None) -> FixOutcome:
        current, log, cost, calls = first, [], 0.0, []
        context_text = json.dumps(context or {}, ensure_ascii=False, indent=1)
        for n in range(1, rounds + 1):
            reviewer_round = bool(feedback) and n == 1
            if current.ok and not reviewer_round:
                break
            tracked = self.tracked(wt)
            named = self.named_in(current.report, tracked)
            wanted = [*named, *self.imported_by(wt, named, tracked), *[p for p in (always_read or []) if p in tracked]]
            code = self.read(wt, list(dict.fromkeys(wanted)))
            problem = (f"<problem kind=\"{kind}\">\n{current.summary}\n\n{current.report[-14_000:]}\n</problem>\n\n"
                       f"<context>\n{context_text}\n</context>")
            if feedback:
                problem += f"\n\n<reviewer_feedback>\n{feedback}\n</reviewer_feedback>"
            if log:
                problem += "\n\n<previous_rounds>\n" + "\n".join(r.line() for r in log) + "\n</previous_rounds>"
            triage_in = (f"{problem}\n\n<tracked_files>\n" + "\n".join(tracked[:600]) + "\n</tracked_files>\n\n"
                         f"<code>\n{json.dumps(code, ensure_ascii=False, indent=1)}\n</code>")
            round_ = FixRound(n, "rejected", "", failing_before=len(current.failing))
            log.append(round_)
            try:
                triage, c = await self.run_skill(INVESTIGATOR, "failure-triage", triage_in, run_id, calls)
            except ValueError as exc:  # output that breaks its contract: the next round tries again
                round_.summary = f"triage output not usable: {str(exc)[:200]}"
                continue
            cost += c
            fix_files = list(dict.fromkeys(f.replace("\\", "/").removeprefix("./") for f in triage["fix_files"]))
            round_.fix_files, round_.summary = fix_files, triage["summary"][:200]
            bad = [f for f in fix_files if not safe_path(f)]
            if bad:
                round_.summary += f"; refused paths {bad}"
                continue
            agent = fix_agent(fix_files)
            round_.agent = agent
            current_files = self.read(wt, fix_files)
            plan = {k: triage[k] for k in ("summary", "root_cause", "fix_files", "fix_plan", "regression_risk")}
            fix_in = (f"{problem}\n\n<approved_investigation>\n{json.dumps(plan, ensure_ascii=False, indent=1)}\n</approved_investigation>\n\n"
                      f"<files_to_change>\n{json.dumps({f: current_files.get(f, '(new file)') for f in fix_files}, ensure_ascii=False, indent=1)}\n"
                      "</files_to_change>")
            try:
                bundle, c = await self.run_skill(agent, "scoped-fix", fix_in, run_id, calls)
            except ValueError as exc:
                round_.summary += f"; fix output not usable: {str(exc)[:200]}"
                continue
            cost += c
            problems = failures(check_bundle(bundle, fix_files)) + self.guard_tests(wt, bundle)
            if problems:
                round_.summary += "; fix refused: " + "; ".join(problems)[:400]
                continue
            round_.commit = self.ws.commit_files(wt, bundle["files"], f"fix(autofix): {triage['summary'][:60]}", run_id)
            after = await check(wt.path)
            round_.failing_after = len(after.failing)
            new = after.failing - current.failing
            better = after.ok or (not new and (len(after.failing) < len(current.failing) or reviewer_round))
            if better:
                round_.result, current = "kept", after
            else:
                self.ws.git("reset", "-q", "--hard", "HEAD~1", cwd=wt.path)
                round_.result = "reverted"
                round_.summary += f"; did not help ({len(after.failing)} failing" + (f", new: {', '.join(sorted(new)[:5])}" if new else "") + ")"
                round_.commit = ""
        return FixOutcome(current, log, round(cost, 6), calls)
