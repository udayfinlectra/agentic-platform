"""Build stages S6–S10 (blueprint §8) on one generic engine.

Per task (from the approved build plan):
  1. context from approved artifacts: component, endpoints, data model, FRs + ACs, threats, UX spec, the application entry
     and the component's folders and file names in the architecture's repository layout (task_context.layout)
  2. skill sub-agents: the first selected skill alone, the rest in parallel with its files as context
     (S6: ux-spec -> structured spec, then wireframing; the spec is also rendered to <layout ux folder>spec.md)
  3. checks K01–K06 for every bundle, plus K07 routes and K10 app entry (S7), K08 UI calls (S9), K09 AC coverage and K11 test
     folders (S10), U01 (S6)
  4. failures go back to the agent (max_attempts, then E2)
  5. the files are committed on the task's own branch/worktree (<topic>--<task>)
On stage approval, integrate_on_approval() merges the stage's task branches into the topic branch (A16; E5 on conflict).
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from governance import layout as L
from governance.code_checks import (
    check_ac_coverage,
    check_app_entry,
    check_bundle,
    check_imports,
    check_routes,
    check_test_folders,
    check_ui_calls,
    check_ux,
)
from governance.git_naming import subagent_branch
from governance.integration_checks import check_integration, is_payment
from governance.urs_checks import failures

from ..gates import GateDecision
from ..runstore import RunStore
from ..scheduler import RunPlan, TaskContext, TaskOutcome
from ..settings import SubagentPolicy
from ..skills import SkillCatalog
from ..workspace import Workspace
from .base import SkillRunner, StageFailed
from .callers import AgentCaller

COMMIT_TYPE = {"S6": "docs", "S7": "feat", "S7c": "feat", "S8": "feat", "S9": "feat", "S10": "test"}


def component_of(task_id: str) -> str:
    return task_id.split("-", 1)[1].upper()


def layout_context(layout: dict[str, Any], comp: dict[str, Any]) -> dict[str, Any]:
    """The component's folders and file names in the repository layout, for the agents (task_context.layout): name, code,
    import_root ("" = repository root, None = not Python), package (dotted import name), tests, ux, migrations,
    contract_tests, docs (folders, or None), files (name hints inside code, e.g. router: api/router.py) and test_folders
    (sub-folders of tests for generated tests; none when the tests folder already is one, e.g. apps/api/tests/unit/x/)."""
    p = L.component_paths(layout, comp)
    folders = [f.strip("/") for f in layout.get("test_folders") or []]
    parts = (p["tests"] or "").strip("/").split("/")
    below = parts[len(parts) - parts[::-1].index("tests"):] if "tests" in parts else parts  # sub-folders of the last tests/
    if set(folders) & set(below):
        folders = []
    return {"name": layout.get("name"), **{k: p[k] for k in ("code", "import_root", "package", "tests", "ux", "migrations",
                                                             "contract_tests", "docs", "files")}, "test_folders": folders}


def render_ux_spec(spec: dict[str, Any], component: dict[str, Any]) -> str:
    out = [f"# UX: {component['name']}", ""]
    for s in spec["screens"]:
        out += [f"## {s['id']} {s['name']}", "", s["purpose"], "", f"Actors: {', '.join(s['actor_ids'])} · FRs: {', '.join(s['fr_refs'])}", "",
                "**Elements**", "", *(f"- {e}" for e in s["elements"]), "", "**Actions**", "",
                *(f"- {a['label']} → {a['endpoint_id']}: {a['result']}" for a in s["actions"]), ""]
    return "\n".join(out)


class BuildStage(SkillRunner):
    def __init__(self, caller: AgentCaller, store: RunStore, workspace: Workspace, catalog: SkillCatalog | None = None,
                 max_attempts: int = 2, subagents: SubagentPolicy | None = None):
        super().__init__(caller, catalog)
        self._store = store
        self._ws = workspace
        self._max_attempts = max_attempts
        self.subagents = subagents or SubagentPolicy()
        self._groups: dict[str, list[tuple[str, list[dict[str, Any]]]]] = {}  # task id -> files per skill sub-agent

    # -- context ------------------------------------------------------------------------------

    def context(self, task) -> dict[str, Any]:
        arch = self._store.read_artifact("architecture_approved")
        req = self._store.read_artifact("requirements_approved")
        comp = next(c for c in arch["components"] if c["id"] == component_of(task.id))
        frs = [f for f in req["functional"] if f["id"] in comp["fr_refs"]]
        fr_ids = {f["id"] for f in frs}
        entry = L.entry_point(arch)
        ctx: dict[str, Any] = {
            "component": comp,
            "file_scope": list(task.payload.get("file_scope", [])),
            "stack": arch["stack"],
            "requirements": frs,
            "acceptance_criteria": [a for a in req["acceptance_criteria"] if a["fr_id"] in fr_ids],
            "endpoints": [e for e in arch["endpoints"] if e["component_id"] == comp["id"] or set(e["fr_refs"]) & fr_ids],
            "all_endpoints": arch["endpoints"],
            "threats": [t for t in arch["threats"] if comp["id"] in t["component_ids"]],
            "middleware_paths": [c["module_path"] for c in arch["components"] if c["kind"] == "middleware"],
            "app_entry": {**entry, "you_write_it": entry["component_id"] == comp["id"] and task.stage == "S7"},
            "layout": layout_context(L.of(arch), comp),
        }
        if comp["kind"] in ("backend", "integration") or task.stage == "S10":
            ctx["data_model"] = arch["data_model"]
        if task.stage == "S9":
            try:
                ctx["ux_spec"] = self._store.read_artifact(f"ux-spec-{comp['id'].lower()}")
            except FileNotFoundError:
                ctx["ux_spec"] = None
        if task.stage in ("S6", "S9"):  # the logo and brand chosen at G-BRAND (committed at the start of Build)
            from .brand import build_context

            brand = build_context(self._store, L.of(arch).get("brand_dir") or "brand/")
            if brand:
                ctx["brand"] = brand
        return ctx

    @staticmethod
    def _user(ctx: dict[str, Any], feedback: str | None, extra: str = "") -> str:
        text = f"<task_context>\n{json.dumps(ctx, ensure_ascii=False, indent=1)}\n</task_context>"
        if extra:
            text += f"\n\n{extra}"
        if feedback:
            text += f"\n\n<review_feedback>\n{feedback}\n</review_feedback>"
        return text

    # -- produce --------------------------------------------------------------------------------

    async def produce(self, task, ctx, feedback, run_id, calls) -> tuple[dict[str, Any], dict[str, Any] | None, float]:
        skills = list(task.payload.get("skills") or [])
        if not skills:
            raise StageFailed(f"task {task.id} has no skills in the approved plan")
        if task.stage == "S6":
            spec, cost = await self.run_skill(task.agent_id, "ux-spec", self._user(ctx, feedback), run_id, calls)
            group = (ctx.get("layout") or {}).get("ux") or ctx["file_scope"][0].removesuffix("**")  # the layout's UX folder
            bundle = {"files": [{"path": f"{group}spec.md", "content": render_ux_spec(spec, ctx["component"]),
                                 "purpose": "UX specification"}], "notes": spec["notes"]}
            if "wireframing" in skills:
                wf, c = await self.run_skill(task.agent_id, "wireframing",
                                             self._user(ctx, feedback, f"<ux_spec>\n{json.dumps(spec, indent=1)}\n</ux_spec>"), run_id, calls)
                bundle = {"files": bundle["files"] + wf["files"], "notes": bundle["notes"] + wf["notes"]}
                cost += c
            return bundle, spec, cost
        problems = self.subagents.check(task.agent_id, skills)
        if problems:
            raise StageFailed("; ".join(problems))
        first, rest = skills[0], skills[1:]
        lead, cost = await self.run_skill(task.agent_id, first, self._user(ctx, feedback), run_id, calls)
        self._groups[task.id] = [(first, lead["files"])]
        if not rest:
            return lead, None, cost
        shown = f"<files_from_{first}>\n{json.dumps(lead['files'], ensure_ascii=False, indent=1)}\n</files_from_{first}>"
        if task.stage == "S7c":  # the integration skills work on the same files: one after another, each on the files so far
            others, merged = [], {f["path"]: f for f in lead["files"]}
            for s in rest:
                so_far = (f"<files_so_far>\n{json.dumps(list(merged.values()), ensure_ascii=False, indent=1)}\n</files_so_far>\n\n"
                          "These files exist already. Return only the files you add or change; a file you change is returned "
                          "in full, keeping what is there.")
                bundle, c = await self.run_skill(task.agent_id, s, self._user(ctx, feedback, so_far), run_id, calls)
                merged.update({f["path"]: f for f in bundle["files"]})
                others.append((bundle, c))
        else:
            others = await asyncio.gather(*(self.run_skill(task.agent_id, s, self._user(ctx, feedback, shown), run_id, calls)
                                            for s in rest))
        # A later skill saw the earlier files, so its version of a file replaces the earlier one (it used to count as
        # "written more than once", K03, and fail the whole task). Two skills that ran side by side and wrote the same file
        # still fail K03: neither saw the other's.
        groups, notes = [(first, list(lead["files"]))], list(lead["notes"])
        for skill, (bundle, c) in zip(rest, others, strict=True):
            mine = {f["path"] for f in bundle["files"]}
            for i in range(len(groups) if task.stage == "S7c" else 1):  # every earlier skill (S7c), else only the lead
                groups[i] = (groups[i][0], [f for f in groups[i][1] if f["path"] not in mine])
            groups.append((skill, list(bundle["files"])))
            notes += bundle["notes"]
            cost += c
        self._groups[task.id] = groups
        return {"files": [f for _, kept in groups for f in kept], "notes": notes}, None, cost

    # -- check ----------------------------------------------------------------------------------

    def check(self, task, ctx, bundle, spec) -> list[str]:
        results = check_bundle(bundle, ctx["file_scope"])
        if all(r.ok for r in results[:1]):
            if task.stage == "S7":
                results.append(check_routes(bundle, [e for e in ctx["all_endpoints"] if e["component_id"] == ctx["component"]["id"]]))
                if ctx["app_entry"]["you_write_it"]:
                    results.append(check_app_entry(bundle, ctx["app_entry"]))
            elif task.stage == "S9":
                results.append(check_ui_calls(bundle, ctx["all_endpoints"]))
            elif task.stage == "S10":
                results.append(check_ac_coverage(bundle, [a["id"] for a in ctx["acceptance_criteria"]]))
                layout = ctx.get("layout") or {}
                if layout.get("tests") and layout.get("test_folders"):
                    results.append(check_test_folders(bundle, layout["tests"], layout["test_folders"]))
            elif task.stage == "S6" and spec is not None:
                results.append(check_ux(spec, ctx["component"]["fr_refs"], {e["id"] for e in ctx["all_endpoints"]}))
            elif task.stage == "S7c":
                results += check_integration(bundle, ctx["component"], payment=is_payment(ctx["component"], ctx["requirements"]))
            if task.stage in ("S7", "S7c"):  # K12: modules are isolated in this layout (isolate_modules)
                try:
                    arch = self._store.read_artifact("architecture_approved")
                except FileNotFoundError:
                    arch = None
                forbidden = L.isolated_packages(L.of(arch), arch, ctx["component"]) if arch else []
                if forbidden:
                    results.append(check_imports(bundle, L.component_paths(L.of(arch), ctx["component"])["code"], forbidden))
        return failures(results)

    # -- sub-agent branches (blueprint §14.2) ----------------------------------------------------

    def _commit_subagents(self, task, wt, run_id: str) -> list[str]:
        """Each skill sub-agent commits on its own branch <topic>--<agent>-<skill> (from the topic); the parent merges them
        into its task branch. Off when subagents.yaml own_branches is false or fewer than two split skills produced files."""
        split = set(self.subagents.splits.get(task.agent_id, []))
        groups = [(skill, files) for skill, files in self._groups.get(task.id, []) if files and skill in split]
        if not self.subagents.own_branches or len(groups) < 2:
            return []
        branches = []
        for skill, files in groups:
            branch = subagent_branch(self._ws.rules, self._ws.topic, task.agent_id, skill)
            swt = self._ws.branch_worktree(branch, self._ws.topic, f"{task.id}:{skill}", branch.replace("/", "_"))
            self._ws.commit_files(swt, files, f"{COMMIT_TYPE[task.stage]}({skill}): {len(files)} files", run_id)
            self._ws.remove_worktree(swt)
            out = self._ws.git("merge", "--no-ff", "-q", "-m", f"chore(subagent): merge {branch}", branch, cwd=wt.path, check=False)
            if self._ws.git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=wt.path, check=False):
                self._ws.git("merge", "--abort", cwd=wt.path, check=False)
                raise StageFailed(f"sub-agent branch {branch} conflicts with its siblings (E5): {out[:200]}")
            branches.append(branch)
        return branches

    # -- run one task ------------------------------------------------------------------------------

    async def run_task(self, tctx: TaskContext) -> TaskOutcome:
        task = tctx.task
        ctx = self.context(task)
        calls: list[str] = []
        cost, problems = 0.0, tctx.feedback
        for attempt in range(1, self._max_attempts + 1):
            bundle, spec, c = await self.produce(task, ctx, problems, tctx.run_id, calls)
            cost += c
            failed = self.check(task, ctx, bundle, spec)
            if not failed:
                wt = self._ws.task_worktree(task.id)
                comp = ctx["component"]
                message = f"{COMMIT_TYPE[task.stage]}({task.agent_id.split('-', 1)[1]}): {comp['name']} ({len(bundle['files'])} files)"
                sub_branches = self._commit_subagents(task, wt, tctx.run_id)
                commit = self._ws.commit_files(wt, [] if sub_branches else bundle["files"], message, tctx.run_id)
                self._ws.remove_worktree(wt)
                artifacts: dict[str, Any] = {f"build-{task.id}": {
                    "task_id": task.id, "stage": task.stage, "component_id": comp["id"], "branch": wt.branch, "commit": commit,
                    "files": [f["path"] for f in bundle["files"]], "notes": bundle["notes"], "calls": calls, "attempts": attempt,
                    "subagent_branches": sub_branches}}
                if spec is not None:
                    artifacts[f"ux-spec-{comp['id'].lower()}"] = spec
                return TaskOutcome(cost_usd=round(cost, 6), artifacts=artifacts,
                                   summary=f"{len(bundle['files'])} files on {wt.branch} ({commit[:8]}); attempts: {attempt}")
            problems = "The automated code checks failed:\n- " + "\n- ".join(failed)
        failed_task = StageFailed(f"task {task.id} not accepted after {self._max_attempts} attempts (E2). Last problems:\n{problems}")
        failed_task.cost_usd = round(cost, 6)  # the scheduler counts what the failed attempts cost
        raise failed_task


def build_executor(stage: BuildStage):
    async def execute(ctx: TaskContext) -> TaskOutcome:
        return await stage.run_task(ctx)
    return execute


def integrate_on_approval(store: RunStore, workspace: Workspace, plan: RunPlan):
    """A16 Integrator: when a build stage is approved, merge its task branches into the topic branch."""
    def integrate(stage: str, decision: GateDecision | None) -> None:
        tasks = [t for t in plan.tasks if t.stage == stage]
        if not tasks or not re.fullmatch(r"S(6|7|7c|8|9|10)", stage):
            return
        branches = [store.read_artifact(f"build-{t.id}")["branch"] for t in tasks]
        merged = workspace.integrate(branches)
        store.write_artifact(f"integration-{stage.lower()}", {"stage": stage, "merged": merged, "topic": workspace.topic,
                                                               "head": workspace.head(workspace.topic),
                                                               "approved_by": decision.reviewer if decision else None})
    return integrate
