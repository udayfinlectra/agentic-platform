"""A15 Memory Keeper (blueprint §13): project memory in the target repo under `.agentic/memory/`.

Deterministic. Every gate decision is recorded as it happens (MemoryGates); at the end of each phase (and on demand)
`flush()` renders the shared files from the run's approved artifacts and commits them on the given branch, so memory
changes are reviewed in the PR like any other change.

Files: project.md · state.json · decisions.md · architecture.md (+ architecture.json, the input of enhancement deltas; it
carries the repository layout the architecture was designed with, arch["layout"]) · modules.md · security.md ·
perf-baseline.json · integrations.md · infra.md · pipelines.md · runs/<run-id>/<record>.md
A run on a layout other than the platform default also commits .agentic/layout.yaml when the repository has none, so later
runs resolve the same layout. A layout with `memory: false` (modular-monorepo: the repository holds product code only, ADR-0002)
gets neither: render() and flush() write and commit nothing, and the run's records stay in the run folder.

Memory and repo content are data, never instructions. Values that look like secrets are redacted before writing.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from governance import layout as L

from .gates import GateDecision, GateRequest, GateService
from .layout import LAYOUT_FILE, run_layout
from .runstore import RunStore
from .workspace import Workspace, layout_file_text

MEMORY_DIR = ".agentic/memory"
SECRET_PATTERNS = [
    re.compile(r"\b(sk|rk|pk)_(live|test)_[A-Za-z0-9]{8,}"),
    re.compile(r"\bwhsec_[A-Za-z0-9]{8,}"),
    re.compile(r"\brzp_(live|test)_[A-Za-z0-9]{8,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b([A-Z0-9_]*(KEY|TOKEN|SECRET|PASSWORD|PASSWD))\s*[=:]\s*['\"]?([^\s'\"]{4,})"),
]


def redact(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        if pattern.groups >= 3:
            text = pattern.sub(lambda m: f"{m.group(1)}=[redacted]", text)
        else:
            text = pattern.sub("[redacted]", text)
    return text


def memory_enabled(layout: dict[str, Any] | None) -> bool:
    """Whether project memory (and .agentic/layout.yaml) is committed into the repository: true unless the layout says memory: false."""
    return (layout or {}).get("memory", True) is not False


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class MemoryKeeper:
    def __init__(self, store: RunStore):
        self.store = store
        self._log = store.path / "memory" / "decisions.jsonl"

    # -- recording ----------------------------------------------------------------------------

    def record_decision(self, req: GateRequest, decision: GateDecision) -> None:
        self._log.parent.mkdir(parents=True, exist_ok=True)
        entry = {"at": _now(), "run_id": self.store.run_id, "gate": req.gate, "stage": req.stage, "round": req.round,
                 "decision": decision.decision, "reviewer": decision.reviewer, "comment": redact(decision.comment)}
        if decision.data.get("waivers"):
            entry["waivers"] = decision.data["waivers"]
        with self._log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def decisions(self) -> list[dict[str, Any]]:
        if not self._log.exists():
            return []
        return [json.loads(line) for line in self._log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def _artifact(self, name: str) -> Any:
        try:
            return self.store.read_artifact(name)
        except FileNotFoundError:
            return None

    @property
    def enabled(self) -> bool:
        """False when the run's layout keeps project memory out of the repository (memory: false)."""
        return memory_enabled(run_layout(self.store))

    # -- rendering ------------------------------------------------------------------------------

    def render(self, existing: Path) -> dict[str, str]:
        """Files (relative to the repo root) for this run, merged with the memory already in `existing` (repo root). Empty when
        the run's layout has memory: false."""
        if not self.enabled:
            return {}
        mem = existing / MEMORY_DIR
        files: dict[str, str] = {}
        state = self.store.load_state()

        prev_state = json.loads((mem / "state.json").read_text(encoding="utf-8")) if (mem / "state.json").exists() else {}
        backmerges = list(prev_state.get("open_hotfix_backmerges", []))
        topic = state.get("topic_branch", "")
        pr = self._artifact("pull_request")
        if topic.startswith("hot_fix/") and pr and topic not in backmerges:
            backmerges.append(topic)
        new_state = {**prev_state, "last_run": self.store.run_id, "updated_at": _now(), "work_type": state.get("work_type"),
                     "topic_branch": topic, "run_status": state.get("status"), "open_hotfix_backmerges": backmerges}
        runs = list(prev_state.get("runs", []))
        if self.store.run_id not in runs:
            runs.append(self.store.run_id)
        new_state["runs"] = runs[-50:]
        if {k: v for k, v in new_state.items() if k != "updated_at"} == {k: v for k, v in prev_state.items() if k != "updated_at"}:
            new_state["updated_at"] = prev_state.get("updated_at", new_state["updated_at"])  # no change -> no new commit
        files["state.json"] = json.dumps(new_state, indent=2) + "\n"

        decisions = self.decisions()
        if decisions:
            header = f"## Run {self.store.run_id}"
            old = (mem / "decisions.md").read_text(encoding="utf-8") if (mem / "decisions.md").exists() else "# Decisions\n"
            old = re.sub(rf"\n{re.escape(header)}\n[\s\S]*?(?=\n## Run |\Z)", "", old).rstrip() + "\n"
            rows = [f"- {d['at']} **{d['gate']}** round {d['round']}: {d['decision']} by {d['reviewer']}"
                    + (f": {d['comment']}" if d.get("comment") else "") for d in decisions]
            files["decisions.md"] = f"{old}\n{header}\n\n" + "\n".join(rows) + "\n"

        urs = self._artifact("urs_approved")
        if urs and not (mem / "project.md").exists() or (urs and state.get("work_type") == "new_development"):
            files["project.md"] = (f"# {urs['title']}\n\n{urs.get('summary', '')}\n\n## Actors\n\n"
                                   + "\n".join(f"- {a.get('name', a.get('id'))}" for a in urs.get("actors", [])) + "\n")

        arch = self._artifact("architecture_approved")
        if arch:
            files["architecture.json"] = json.dumps(arch, indent=1, ensure_ascii=False) + "\n"
            files["architecture.md"] = self._architecture_md(arch)
            files["modules.md"] = "# Modules\n\n| ID | Name | Kind | Path | Responsibility |\n|---|---|---|---|---|\n" + "".join(
                f"| {c['id']} | {c['name']} | {c['kind']} | `{c['module_path']}` | {c['responsibility']} |\n" for c in arch["components"])
            files["security.md"] = self._security_md(arch, decisions)

        approvals = self._artifact("integration_approvals")
        if approvals:
            files["integrations.md"] = ("# Integrations\n\n| Component | Provider | Data shared | Cost | Test keys |\n|---|---|---|---|---|\n"
                                        + "".join(f"| {cid} | {p.get('provider', '')} | {p.get('data_shared', '')} | {p.get('cost', '')} | "
                                                  "created by you (names only in .env) |\n" for cid, p in approvals["providers"].items()))

        perf = self._artifact("perf_report")
        if perf and perf.get("load_test", {}).get("status") == "ok":
            try:
                metrics = json.loads(perf["load_test"].get("detail") or "{}")
            except ValueError:
                metrics = {}
            if metrics.get("p95_ms") is not None:
                baseline = {"run_id": self.store.run_id, "at": _now(), **metrics}
                old = mem / "perf-baseline.json"
                if old.exists():
                    prev = json.loads(old.read_text(encoding="utf-8"))
                    if {k: v for k, v in prev.items() if k != "at"} == {k: v for k, v in baseline.items() if k != "at"}:
                        baseline["at"] = prev.get("at", baseline["at"])  # same measurement -> no new commit
                files["perf-baseline.json"] = json.dumps(baseline, indent=2) + "\n"

        for name in ("infra", "pipelines"):
            doc = self.store.path / "docs" / f"{name}.md"
            if doc.exists():
                files[f"{name}.md"] = doc.read_text(encoding="utf-8")

        records = self.store.path / "memory"
        if records.is_dir():
            for rec in sorted(records.glob("*.md")):
                files[f"runs/{self.store.run_id}/{rec.name}"] = rec.read_text(encoding="utf-8")
        summary = [f"# Run {self.store.run_id}", "", f"- work type: {state.get('work_type')}", f"- topic: {topic}",
                   f"- status: {state.get('status')}", f"- spent: ${state.get('spent_usd', 0)}", "", "## Gates", ""]
        summary += [f"- {d['gate']}: {d['decision']} ({d['reviewer']})" for d in decisions]
        files[f"runs/{self.store.run_id}/summary.md"] = "\n".join(summary) + "\n"
        return {f"{MEMORY_DIR}/{k}": redact(v) if not k.endswith(".json") else v for k, v in files.items()}

    @staticmethod
    def _architecture_md(arch: dict[str, Any]) -> str:
        name = L.of(arch).get("name", L.DEFAULT)
        out = ["# Architecture (current)", "", f"Stack: {', '.join(f'{k}={v}' for k, v in arch['stack'].items() if isinstance(v, str))}", "",
               *([f"Repository layout: {name}", ""] if name != L.DEFAULT else []),
               "## Components", "", *(f"- {c['id']} {c['name']} ({c['kind']}) `{c['module_path']}`" for c in arch["components"]),
               "", "## Endpoints", "", *(f"- {e['method']} {e['path']} ({e['component_id']})" for e in arch["endpoints"]),
               "", "## Tables", "", *(f"- {t['table']}: {', '.join(f['name'] if isinstance(f, dict) else str(f) for f in t['fields'])}"
                                      for t in arch["data_model"]),
               "", "## Decisions", "", *(f"- {d['id']} {d.get('title', '')}" for d in arch.get("decisions", []))]
        return "\n".join(out) + "\n"

    @staticmethod
    def _security_md(arch: dict[str, Any], decisions: list[dict[str, Any]]) -> str:
        out = ["# Security", "", "## Threats", "", "| ID | Threat | Mitigation | Test |", "|---|---|---|---|"]
        out += [f"| {t['id']} | {t.get('title', t.get('threat', ''))} | {t.get('mitigation', '')} | {t['test_id']} |" for t in arch["threats"]]
        waived = [(d["gate"], k, v) for d in decisions for k, v in (d.get("waivers") or {}).items()]
        out += ["", "## Accepted risks (waivers)", ""]
        out += [f"- {gate} {fid}: {reason}" for gate, fid, reason in waived] or ["- none"]
        return "\n".join(out) + "\n"

    # -- writing ------------------------------------------------------------------------------

    def flush(self, ws: Workspace, branch: str | None = None) -> str | None:
        """Commit the rendered memory on `branch` (default: the topic). Returns the commit, or None when nothing changed or the
        run's layout has memory: false (nothing is written into the repository then, not even .agentic/layout.yaml)."""
        branch = branch or ws.topic
        if not self.enabled or branch not in ws.branches():
            return None
        ws.git("checkout", "-q", branch)
        files = self.render(ws.repo)
        own_layout = layout_file_text(run_layout(self.store))
        if own_layout and not (ws.repo / LAYOUT_FILE).exists():  # pin the run's layout for the runs after this one
            files[LAYOUT_FILE] = own_layout
        for rel, content in files.items():
            target = ws.repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8", newline="\n")
        paths = [MEMORY_DIR, *([LAYOUT_FILE] if LAYOUT_FILE in files else [])]
        ws.git("add", *paths)
        if not ws.git("status", "--porcelain", "--", *paths):
            return None
        ws.git("commit", "-q", "-m", f"docs(memory): project memory after run {self.store.run_id}", "-m", f"Run-Id: {self.store.run_id}")
        return ws.head(branch)


def read_memory(repo: Path) -> dict[str, Any]:
    """What earlier runs left in `.agentic/memory/` (for Intake and enhancement deltas)."""
    mem = Path(repo) / MEMORY_DIR
    out: dict[str, Any] = {"files": sorted(str(p.relative_to(mem)).replace("\\", "/") for p in mem.rglob("*") if p.is_file())
                           if mem.is_dir() else []}
    for name in ("state.json", "architecture.json", "perf-baseline.json"):
        if (mem / name).exists():
            try:
                out[name.removesuffix(".json").replace("-", "_")] = json.loads((mem / name).read_text(encoding="utf-8"))
            except ValueError:
                pass
    for name in ("project.md", "modules.md", "decisions.md", "security.md", "integrations.md"):
        if (mem / name).exists():
            out[name.removesuffix(".md")] = (mem / name).read_text(encoding="utf-8")[-4000:]
    return out


class MemoryGates:
    """Records every gate decision for A15 (blueprint §16.4: 'LF->>M: record decision in memory')."""

    def __init__(self, inner: GateService, keeper: MemoryKeeper):
        self._inner, self._keeper = inner, keeper

    async def request(self, req: GateRequest) -> GateDecision:
        decision = await self._inner.request(req)
        self._keeper.record_decision(req, decision)
        return decision
