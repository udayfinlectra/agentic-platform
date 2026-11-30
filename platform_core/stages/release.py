"""Release phase S16–S19 (blueprint §10): delivery decision, W5 Infra (Terraform on local Docker) in parallel with
W6 CI/CD (GitHub Actions), then apply with a smoke test and rollback.

    S16 G-DELIVERY  the merged code must be in `development`; the person picks scope: both · infra · cicd · skip
                    (only infra · skip when the repository layout does not allow CI/CD workflows, e.g. modular-monorepo)
    S17 W5 Infra    Terraform in the layout's Terraform folder (release.infra_dir; python-web-v1: infra/) on branch
                    infra/<name>; checks T01–T07; fmt, init, validate, plan (tflint / checkov when installed); a plan
                    that deletes or replaces resources opens E6
    S18 W6 CI/CD    workflows under .github/workflows/ on branch cicd/<name>; checks C01–C08; actionlint when installed;
                    never offered, and nothing under .github/ written, when the layout's release.workflows is false
    S19 G-APPLY     the person approves the apply
    S19b            terraform apply of the approved commit, smoke test; on failure roll back to the last applied
                    commit, or remove the new resources when nothing was applied before

The repository layout comes from the approved architecture (platform_core.layout.run_layout); the packaging files the agents
are shown (Dockerfile, compose file, .env.example, requirements) are the layout's (governance.layout.packaging).

Honesty rules: nothing is applied before G-APPLY; a missing tool is reported as not_run, never faked; Terraform state
stays outside the repository; secret values come from the project's `.env` into a temporary *.auto.tfvars.json that is
deleted right after use; pushing branches / opening PRs only when push=True and `origin` exists.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from governance import layout as L
from governance.cicd_checks import WORKFLOWS_DIR, check_workflows, workflows_allowed
from governance.git_naming import topic_branch
from governance.infra_checks import check_terraform, destructive_changes, hcl_blocks, plan_summary
from governance.infra_checks import infra_dir as layout_infra_dir
from governance.urs_checks import failures

from ..gates import GateDecision, GateRequest, GateService
from ..layout import run_layout
from ..runstore import RunStore
from ..scheduler import RunPlan, TaskContext, TaskOutcome
from ..skills import SkillCatalog
from ..tools import CommandResult, Runner, default_runner, docker_available, find_tool, tool_command
from ..workspace import Workspace
from .base import SkillRunner, StageFailed
from .callers import AgentCaller
from .delivery import HttpGet, http_status

INFRA, CICD = "w5-infra", "w6-cicd"
SCOPES = ("both", "infra", "cicd", "skip")
TARGETS = ("local", "cloud")
CONFIG = Path(__file__).resolve().parents[2] / "config" / "delivery.yaml"
INFRA_GITIGNORE = ".terraform/\ntfplan\n*.tfstate\n*.tfstate.*\n*.auto.tfvars.json\n"
NEEDS = {"S17": "infra", "S18": "cicd", "S19": "infra", "S19b": "infra"}

RELEASE_STAGES = [
    ("S16", "Delivery decision", "G-DELIVERY", "delivery-decision", "w1-work-type", []),
    ("S17", "Infra", "G-INFRA", "infra", INFRA, ["delivery-decision"]),
    ("S18", "CI/CD", "G-CICD", "cicd", CICD, ["delivery-decision"]),
    ("S19", "Apply approval", "G-APPLY", "apply-request", INFRA, ["infra", "cicd"]),
    ("S19b", "Apply and smoke test", None, "apply", INFRA, ["apply-request"]),
]


def release_plan(run_id: str, work_type: str, topic: str, budget_usd: float) -> RunPlan:
    return RunPlan.from_dict({
        "run_id": f"{run_id}-release", "work_type": work_type, "topic_branch": topic, "budget_usd": budget_usd,
        "stages": [{"name": s, "title": t, "gate": g} for s, t, g, *_ in RELEASE_STAGES],
        "tasks": [{"id": tid, "stage": s, "agent_id": a, "depends_on": d} for s, _, _, tid, a, d in RELEASE_STAGES],
    })


def load_config(path: Path = CONFIG) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def in_scope(scope: str, stage: str, workflows: bool = True) -> bool:
    """The stage runs for this scope (CI/CD never runs when the layout does not allow workflows)."""
    need = NEEDS.get(stage)
    if need == "cicd" and not workflows:
        return False
    return need is None or scope == "both" or scope == need


def offered_scopes(layout: dict[str, Any]) -> tuple[str, ...]:
    """The scopes G-DELIVERY offers: all of them, or only infra and skip when the layout does not allow CI/CD workflows."""
    return SCOPES if workflows_allowed(layout) else tuple(s for s in SCOPES if s not in ("both", "cicd"))


def no_workflows(layout: dict[str, Any]) -> str:
    return (f"CI/CD is not offered: the repository layout {layout.get('name', '')} does not allow workflows "
            "(agents never change .github/ there)")


def repo_root_from(folder: str) -> str:
    """The repository root seen from a repo-relative folder: infra/ -> .., infra/terraform/envs/local/ -> ../../../.."""
    depth = len([p for p in folder.split("/") if p])
    return "/".join([".."] * depth) or "."


def read_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def default_target(cfg: dict[str, Any]) -> str:
    return cfg.get("profile") or "local"


def target_problem(cfg: dict[str, Any], target: str) -> str | None:
    """Why a deployment target cannot be chosen, or None when it can."""
    if target not in TARGETS:
        return f"unknown target {target!r}; choose {' or '.join(TARGETS)}"
    spec = (cfg.get("targets") or {}).get(target, {"available": target == "local"})
    if not spec.get("available", False):
        return f"{target} is not available yet: {spec.get('reason', 'not configured')}"
    return None


class ReleaseGates:
    """G-DELIVERY must carry a scope and decides the deployment target (local or cloud; blank = the default from
    config/delivery.yaml, local). Asked again without a valid scope or with a target that is not available. Gates of
    stages outside the scope are approved by the platform without asking (recorded by the RecordingGates around this)."""

    def __init__(self, inner: GateService, store: RunStore, max_asks: int = 3, config: dict[str, Any] | None = None,
                 layout: dict[str, Any] | None = None):
        self._inner, self._store, self._max_asks = inner, store, max_asks
        self._cfg = config or load_config()
        self._layout = layout

    @property
    def layout(self) -> dict[str, Any]:
        """The run's repository layout: the one given, else the approved architecture's (run_layout)."""
        return self._layout if self._layout is not None else run_layout(self._store)

    def scope(self) -> str:
        try:
            return self._store.read_artifact("delivery_scope")["scope"]
        except FileNotFoundError:
            return "both"

    async def request(self, req: GateRequest) -> GateDecision:
        layout = self.layout
        workflows = workflows_allowed(layout)
        if req.gate == "G-DELIVERY":
            default = default_target(self._cfg)
            scopes = offered_scopes(layout)
            offered = {t: (self._cfg.get("targets") or {}).get(t, {}) for t in TARGETS}
            lines = [f"  {t}: {o.get('label', t)}" + ("" if not target_problem(self._cfg, t) else f" (not available: {o.get('reason', '')})")
                     for t, o in offered.items()]
            note = (f"\nChoose scope: {' · '.join(scopes)} (decision.data.scope)." + ("" if workflows else f" {no_workflows(layout)}.")
                    + f"\nChoose target: local · cloud (decision.data.target; blank = {default}).\n" + "\n".join(lines))
            data = {**req.data, "scopes": scopes, "targets": TARGETS, "default_target": default,
                    "available_targets": [t for t in TARGETS if not target_problem(self._cfg, t)],
                    "infra_dir": layout_infra_dir(layout), "workflows": workflows}
            current = GateRequest(req.gate, req.stage, req.round, req.summary + note, req.artifacts, req.allowed, data)
            decision = None
            for _ in range(self._max_asks):
                decision = await self._inner.request(current)
                if decision.decision != "approve":
                    return decision
                target = str(decision.data.get("target") or "").strip() or default
                scope = decision.data.get("scope")
                problems = [] if scope in scopes else [
                    f"a valid scope ({scope} needs CI/CD; {no_workflows(layout)}; choose {' or '.join(scopes)})" if scope in SCOPES
                    else "a valid scope"]
                if decision.data.get("scope") != "skip" and (why := target_problem(self._cfg, target)):
                    problems.append(f"a target that is available ({why})")
                if not problems:
                    self._store.write_artifact("delivery_scope", {"scope": decision.data["scope"], "target": target, "by": decision.reviewer,
                                                                  "target_defaulted": not decision.data.get("target")})
                    return decision
                current = GateRequest(req.gate, req.stage, req.round, req.summary + note + "\nStill missing: " + "; ".join(problems),
                                      req.artifacts, req.allowed, data)
            return GateDecision("request_changes", reviewer=decision.reviewer if decision else "unknown",
                                comment="no valid delivery scope and target given")
        if req.stage and not in_scope(self.scope(), req.stage, workflows):
            not_offered = NEEDS.get(req.stage) == "cicd" and not workflows
            reason = no_workflows(layout) if not_offered else f"skipped at G-DELIVERY (scope={self.scope()})"
            return GateDecision("approve", reviewer="platform", comment=reason)
        return await self._inner.request(req)


class Release(SkillRunner):
    def __init__(self, caller: AgentCaller, store: RunStore, workspace: Workspace, gates: GateService,
                 catalog: SkillCatalog | None = None, runner: Runner = default_runner, http_get: HttpGet = http_status,
                 config: dict[str, Any] | None = None, push: bool = False, max_attempts: int = 2,
                 layout: dict[str, Any] | None = None):
        super().__init__(caller, catalog)
        self._layout = layout
        self.store, self.ws, self.gates, self.runner, self.http_get, self.push = store, workspace, gates, runner, http_get, push
        self.cfg = config or load_config()
        self.max_attempts = max_attempts
        self.name = workspace.topic.split("/", 1)[-1].split(workspace.rules.task_separator)[0]  # feature/leave-email -> leave-email
        self.infra_branch = topic_branch(workspace.rules, "infra", self.name)
        self.cicd_branch = topic_branch(workspace.rules, "cicd", self.name)
        tf = self.cfg["terraform"]
        self.state_file = Path(tf["state_dir"]) / f"{re.sub(r'[^a-z0-9-]', '-', workspace.repo.name.lower())}-{self.name}.tfstate"
        self.last_applied_file = self.state_file.with_suffix(".last_applied.json")
        self.env_file = workspace.repo / self.cfg.get("apply", {}).get("env_file", ".env")

    # ---- helpers -----------------------------------------------------------------------------

    @property
    def layout(self) -> dict[str, Any]:
        """The run's repository layout: the one given, else the approved architecture's (run_layout)."""
        return self._layout if self._layout is not None else run_layout(self.store)

    @property
    def infra_dir(self) -> str:
        """The Terraform folder in the repository, ending in "/" (layout release.infra_dir; python-web-v1: infra/)."""
        return layout_infra_dir(self.layout)

    @property
    def workflows(self) -> bool:
        """The layout lets agents write CI/CD workflows (release.workflows; modular-monorepo: no)."""
        return workflows_allowed(self.layout)

    def _infra_path(self, root: Path) -> Path:
        return root / self.infra_dir.rstrip("/")

    def _artifact(self, name: str, default: Any = None) -> Any:
        try:
            return self.store.read_artifact(name)
        except FileNotFoundError:
            return default

    def scope(self) -> str:
        return self._artifact("delivery_scope", {"scope": "both"})["scope"]

    def _skipped(self, stage: str) -> TaskOutcome | None:
        if in_scope(self.scope(), stage, self.workflows):
            return None
        if NEEDS.get(stage) == "cicd" and not self.workflows:
            return TaskOutcome(summary=no_workflows(self.layout))
        return TaskOutcome(summary=f"skipped at G-DELIVERY (scope={self.scope()})")

    def _show(self, path: str | None) -> str:
        """A file's content on the integration branch ("" when the layout has no such file)."""
        if not path:
            return ""
        return self.ws.git("show", f"{self.ws.rules.integration}:{path}", check=False)

    @staticmethod
    def _write(root: Path, files: list[dict[str, str]]) -> None:
        for f in files:
            target = root / f["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f["content"], encoding="utf-8", newline="\n")

    def _tool(self, exe: str, args: list[str], cwd: Path, timeout: int = 120) -> dict[str, Any]:
        base = tool_command(exe) or [exe]
        if self.runner([*base, "--version"], cwd, 30).code != 0:
            return {"tool": exe, "status": "not_run", "detail": f"{exe} is not installed (scripts/install-tools.ps1 -Only {exe})"}
        res = self.runner([*base, *args], cwd, timeout)
        return {"tool": exe, "status": "ok" if res.code == 0 else "findings", "detail": (res.stdout + res.stderr)[-1500:]}

    def _tf(self, args: list[str], cwd: Path, timeout_key: str):
        return self.runner(["terraform", *args], cwd, int(self.cfg["terraform"]["timeouts"].get(timeout_key, 600)))

    def _tfvars(self, infra_dir: Path, *, placeholders: bool) -> tuple[Path, list[str]]:
        """Write values for the declared variables from .env into a temporary auto.tfvars.json.
        Returns the file and the variables that have no value (filled with a placeholder when `placeholders`)."""
        tf = "\n".join(p.read_text(encoding="utf-8") for p in infra_dir.glob("*.tf"))
        env = read_env_file(self.env_file)
        values, missing = {}, []
        for name, body in hcl_blocks(tf, "variable"):
            if re.search(r"^\s*default\s*=", body, re.MULTILINE):
                continue
            if name.upper() in env:
                values[name] = env[name.upper()]
            else:
                missing.append(name)
                if placeholders:
                    values[name] = "plan-placeholder"
        path = infra_dir / "platform.auto.tfvars.json"
        path.write_text(json.dumps(values), encoding="utf-8")
        return path, missing

    def _init(self, infra_dir: Path):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        cache = self.cfg["terraform"].get("plugin_cache_dir")
        if cache:
            import os
            os.environ.setdefault("TF_PLUGIN_CACHE_DIR", cache)
        return self._tf(["init", "-input=false", "-no-color", f"-backend-config=path={self.state_file}"], infra_dir, "init")

    def _open_pr(self, branch: str, title: str, body: str) -> dict[str, Any]:
        info: dict[str, Any] = {"base": self.ws.rules.integration, "head": branch, "status": "not_pushed"}
        if not self.push:
            info["reason"] = "push disabled (enable explicitly)"
        elif "origin" not in self.ws.git("remote").split():
            info["reason"] = "the repository has no 'origin' remote"
        else:
            self.ws.git("push", "-u", "origin", branch)
            body_file = self.store.path / f"pr-{branch.replace('/', '-')}.md"
            body_file.write_text(body, encoding="utf-8")
            res = self.runner(["gh", "pr", "create", "--base", self.ws.rules.integration, "--head", branch, "--title", title,
                               "--body-file", str(body_file)], self.ws.repo, 120)
            info.update(status="opened" if res.code == 0 else "failed", url=res.stdout.strip(), error=res.stderr.strip()[:300])
        return info

    # ---- S16 ---------------------------------------------------------------------------------

    async def delivery_decision(self, ctx: TaskContext) -> TaskOutcome:
        integration = self.ws.rules.integration
        if self.ws.topic in self.ws.branches() and not self.ws.is_merged(self.ws.topic, integration):
            raise StageFailed(f"{self.ws.topic} is not merged into {integration} yet; merge its pull request first (G-PR).")
        arch = self._artifact("architecture_approved", {"deployment": {"services": []}})
        services = ", ".join(s["name"] for s in arch["deployment"]["services"]) or "none"
        info = {"integration_head": self.ws.head(integration), "services": services, "infra_branch": self.infra_branch,
                "cicd_branch": self.cicd_branch, "default_target": default_target(self.cfg), "layout": self.layout.get("name"),
                "infra_dir": self.infra_dir, "workflows": self.workflows, "scopes": list(offered_scopes(self.layout)),
                "packaging": L.packaging(self.layout)}
        cicd = f"CI/CD: GitHub Actions ({self.cicd_branch})" if self.workflows else no_workflows(self.layout)
        return TaskOutcome(artifacts={"release_context": info}, summary=(
            f"{integration} at {info['integration_head'][:8]}; infra: Terraform for {services} in {self.infra_dir} "
            f"({self.infra_branch}); {cicd}; deployment target: {default_target(self.cfg)} unless you choose otherwise"))

    @property
    def target(self) -> str:
        """The deployment target decided at G-DELIVERY (default from config/delivery.yaml: local)."""
        return self._artifact("delivery_scope", {}).get("target") or default_target(self.cfg)

    # ---- S17 W5 Infra ----------------------------------------------------------------------------

    async def _e6(self, destructive: list[dict[str, Any]], ctx: TaskContext) -> GateDecision:
        req = GateRequest(gate="E6", stage="S17", round=1 + self.store.gate_rounds("E6"),
                          summary="The Terraform plan deletes or replaces: " + ", ".join(f"{d['address']} ({d['action']})" for d in destructive)
                          + "\naccept (give a reason in the comment) · send_back · stop",
                          allowed=("accept", "send_back", "stop"), data={"destructive": destructive, "task": ctx.task.id})
        return await self.gates.request(req)

    async def infra(self, ctx: TaskContext) -> TaskOutcome:
        if skipped := self._skipped("S17"):
            return skipped
        if why := target_problem(self.cfg, self.target):
            raise StageFailed(f"S17 cannot build for this target: {why}")
        if self.runner(["terraform", "version"], self.ws.repo, 30).code != 0:
            raise StageFailed("terraform is not installed; install it to run S17 (nothing was faked)")
        ok, why = docker_available(self.runner)
        if not ok:
            raise StageFailed(f"E4: planning against local Docker needs a running Docker engine ({why}). Start Docker Desktop and re-run.")
        arch = self._artifact("architecture_approved")
        folder, pk = self.infra_dir, L.packaging(self.layout)
        shown = {"name": self.layout.get("name"), "infra_dir": folder, "repo_root_from_infra_dir": repo_root_from(folder),
                 "dockerfile": pk.get("dockerfile", ""), "compose": pk.get("compose", ""), "env_example": pk.get("env_example", "")}
        context = json.dumps({"deployment": arch["deployment"], "components": [{k: c[k] for k in ("id", "name", "kind")} for c in arch["components"]],
                              "stack": arch["stack"], "dockerfile": self._show(pk.get("dockerfile")),
                              "compose_yaml": self._show(pk.get("compose")), "env_example": self._show(pk.get("env_example")),
                              "file_scope": [f"{folder}**"], "layout": shown}, ensure_ascii=False)
        calls: list[str] = []
        cost, problems, e6 = 0.0, ctx.feedback, None
        for attempt in range(1, self.max_attempts + 1):
            user = f"<context>\n{context}\n</context>" + (f"\n\n<review_feedback>\n{problems}\n</review_feedback>" if problems else "")
            bundle, c = await self.run_skill(INFRA, "terraform-authoring", user, ctx.run_id, calls)
            cost += c
            failed = failures(check_terraform(bundle, arch["deployment"], self.target, self.layout))
            if failed:
                problems = "The automated infra checks failed:\n- " + "\n- ".join(failed)
                continue
            wt = self.ws.branch_worktree(self.infra_branch, self.ws.rules.integration, ctx.task.id)
            infra_dir = self._infra_path(wt.path)
            try:
                self._write(wt.path, [*bundle["files"], {"path": f"{folder}.gitignore", "content": INFRA_GITIGNORE}])
                steps: dict[str, Any] = {}
                fmt = self._tf(["fmt", "-recursive", "-no-color"], infra_dir, "validate")
                steps["fmt"] = "ok" if fmt.code == 0 else f"failed: {fmt.stderr[:300]}"
                init = self._init(infra_dir)
                if init.code != 0:
                    raise StageFailed(f"terraform init failed: {(init.stderr or init.stdout)[-800:]}")
                steps["init"] = "ok"
                val = self._tf(["validate", "-no-color"], infra_dir, "validate")
                if val.code != 0:
                    problems = f"terraform validate failed:\n{(val.stderr or val.stdout)[-1500:]}"
                    self.ws.remove_worktree(wt, delete_branch=True)
                    continue
                steps["validate"] = "ok"
                steps["tflint"] = self._tool("tflint", ["--no-color"], infra_dir)
                steps["checkov"] = self._tool("checkov", ["-d", ".", "--quiet", "--compact"], infra_dir, 300)
                tfvars, placeholders = self._tfvars(infra_dir, placeholders=True)
                try:
                    plan = self._tf(["plan", "-input=false", "-no-color", "-out=tfplan"], infra_dir, "plan")
                finally:
                    tfvars.unlink(missing_ok=True)
                if plan.code != 0:
                    problems = f"terraform plan failed:\n{(plan.stderr or plan.stdout)[-1500:]}"
                    self.ws.remove_worktree(wt, delete_branch=True)
                    continue
                shown = self._tf(["show", "-json", "-no-color", "tfplan"], infra_dir, "validate")
                plan_json = json.loads(shown.stdout or "{}")
                destructive = destructive_changes(plan_json)
                if destructive:
                    decision = await self._e6(destructive, ctx)
                    if decision.decision == "stop":
                        raise StageFailed(f"stopped at E6: {decision.comment or 'destructive change refused'}")
                    if decision.decision == "send_back":
                        problems = ("The plan deletes or replaces " + ", ".join(d["address"] for d in destructive)
                                    + ". Change the Terraform so existing resources are kept." + (f" Reviewer: {decision.comment}" if decision.comment else ""))
                        self.ws.remove_worktree(wt, delete_branch=True)
                        continue
                    if not decision.comment.strip():
                        raise StageFailed("E6 accept needs a reason in the comment")
                    e6 = {"accepted_by": decision.reviewer, "reason": decision.comment, "destructive": destructive}
                (infra_dir / "tfplan").unlink(missing_ok=True)
                files = [{"path": str(p.relative_to(wt.path)).replace("\\", "/"), "content": p.read_text(encoding="utf-8")}
                         for p in sorted(infra_dir.rglob("*")) if p.is_file() and ".terraform" not in p.parts]
                commit = self.ws.commit_files(wt, files, f"build(infra): Terraform for local Docker ({len(files)} files)", ctx.run_id)
            finally:
                if wt.path.exists():
                    self.ws.remove_worktree(wt)
            summary = plan_summary(plan_json)
            info = {"branch": self.infra_branch, "commit": commit, "files": [f["path"] for f in files], "steps": steps, "plan": summary,
                    "planned_with_placeholders": placeholders, "destructive": destructive, "e6": e6, "attempts": attempt, "calls": calls,
                    "state_file": str(self.state_file), "target": self.target, "infra_dir": folder}
            self.store.write_artifact("infra", info)
            return TaskOutcome(cost_usd=round(cost, 6), artifacts={"infra": info}, summary=(
                f"target {self.target}; plan: {summary['create']} to create, {summary['update']} to update, {summary['replace']} to replace, "
                f"{summary['delete']} to delete; tflint {steps['tflint']['status']}, checkov {steps['checkov']['status']}"
                + (f"; placeholders for {', '.join(placeholders)} (put them in .env before G-APPLY)" if placeholders else "")))
        raise StageFailed(f"Infra not accepted after {self.max_attempts} attempts (E2). Last problems:\n{problems}")

    # ---- S18 W6 CI/CD ------------------------------------------------------------------------

    async def cicd(self, ctx: TaskContext) -> TaskOutcome:
        if skipped := self._skipped("S18"):
            return skipped
        integration = self.cfg.get("cicd", {}).get("integration_branch", self.ws.rules.integration)
        files_on_dev = self.ws.git("ls-tree", "-r", "--name-only", self.ws.rules.integration).splitlines()
        pk = L.packaging(self.layout)
        setup = L.pytest_setup(self.layout, self._artifact("architecture_approved"))  # tests, pythonpath, coverage folders
        shown = {"name": self.layout.get("name"), "workflows_dir": WORKFLOWS_DIR, "dockerfile": pk.get("dockerfile", ""),
                 "requirements": pk.get("requirements", ""), **setup}
        context = json.dumps({"files": files_on_dev[:400], "dockerfile": self._show(pk.get("dockerfile")),
                              "requirements_txt": self._show(pk.get("requirements")), "integration_branch": integration,
                              "file_scope": [f"{WORKFLOWS_DIR}**"], "layout": shown}, ensure_ascii=False)
        calls: list[str] = []
        cost, problems = 0.0, ctx.feedback
        for attempt in range(1, self.max_attempts + 1):
            user = f"<context>\n{context}\n</context>" + (f"\n\n<review_feedback>\n{problems}\n</review_feedback>" if problems else "")
            bundle, c = await self.run_skill(CICD, "github-actions-authoring", user, ctx.run_id, calls)
            cost += c
            failed = failures(check_workflows(bundle, integration, self.layout))
            if failed:
                problems = "The automated CI/CD checks failed:\n- " + "\n- ".join(failed)
                continue
            wt = self.ws.branch_worktree(self.cicd_branch, self.ws.rules.integration, ctx.task.id)
            try:
                self._write(wt.path, bundle["files"])
                lint = self._tool("actionlint", ["-no-color"], wt.path)
                if lint["status"] == "findings":
                    problems = f"actionlint found problems:\n{lint['detail']}"
                    self.ws.remove_worktree(wt, delete_branch=True)
                    continue
                commit = self.ws.commit_files(wt, bundle["files"], f"ci(cicd): GitHub Actions workflows ({len(bundle['files'])} files)", ctx.run_id)
            finally:
                if wt.path.exists():
                    self.ws.remove_worktree(wt)
            dry = self._act_dry_run(commit)
            info = {"branch": self.cicd_branch, "commit": commit, "files": [f["path"] for f in bundle["files"]], "actionlint": lint,
                    "dry_run": dry, "attempts": attempt, "calls": calls}
            self.store.write_artifact("cicd", info)
            return TaskOutcome(cost_usd=round(cost, 6), artifacts={"cicd": info},
                               summary=f"{len(bundle['files'])} workflow files on {self.cicd_branch}; actionlint {lint['status']}; dry run {dry['status']}")
        raise StageFailed(f"CI/CD not accepted after {self.max_attempts} attempts (E2). Last problems:\n{problems}")

    def _act_dry_run(self, commit: str) -> dict[str, Any]:
        """`act -n pull_request` on a detached checkout of the commit: parses the workflows and plans the jobs without
        running them. Needs act and a running Docker engine; otherwise not_run."""
        if not find_tool("act"):
            return {"tool": "act", "status": "not_run", "detail": "act is not installed (scripts/install-tools.ps1 -Only act)"}
        ok, why = docker_available(self.runner)
        if not ok:
            return {"tool": "act", "status": "not_run", "detail": f"act needs a running Docker engine ({why})"}
        path = self.ws.checkout_worktree(commit, f"act-{commit[:8]}")
        try:
            return self._tool("act", ["pull_request", "-n", "--container-architecture", "linux/amd64"], path, 300)
        finally:
            self.ws.git("worktree", "remove", "--force", str(path), check=False)

    # ---- S19 Apply ----------------------------------------------------------------------------

    async def apply_request(self, ctx: TaskContext) -> TaskOutcome:
        if skipped := self._skipped("S19"):
            return skipped
        infra = self.store.read_artifact("infra")
        missing = [n for n in infra["planned_with_placeholders"] if n.upper() not in read_env_file(self.env_file)]
        if missing:
            raise StageFailed(f"values missing in {self.env_file} for: {', '.join(n.upper() for n in missing)}. Add them, then re-run.")
        p = infra["plan"]
        return TaskOutcome(summary=(f"apply {self.infra_branch} at {infra['commit'][:8]} to local Docker: {p['create']} create, "
                                    f"{p['update']} update, {p['replace']} replace, {p['delete']} delete"
                                    + (f"; E6 accepted: {infra['e6']['reason']}" if infra.get("e6") else "")))

    def _apply_commit(self, commit: str, label: str) -> tuple[Any, Path]:
        path = self.ws.checkout_worktree(commit, label)
        infra_dir = self._infra_path(path)
        if not infra_dir.is_dir():
            return CommandResult(1, "", f"commit {commit[:8]} has no {self.infra_dir} folder"), path
        init = self._init(infra_dir)
        if init.code != 0:
            return init, path
        tfvars, _ = self._tfvars(infra_dir, placeholders=False)
        try:
            return self._tf(["apply", "-input=false", "-auto-approve", "-no-color"], infra_dir, "apply"), path
        finally:
            tfvars.unlink(missing_ok=True)

    def _app_url(self, infra_dir: Path) -> str:
        out = self._tf(["output", "-json", "-no-color"], infra_dir, "validate")
        try:
            for name, item in json.loads(out.stdout or "{}").items():
                if "url" in name.lower() and isinstance(item.get("value"), str):
                    return item["value"].rstrip("/")
        except (ValueError, AttributeError):
            pass
        arch = self._artifact("architecture_approved")
        app = next((s for s in arch["deployment"]["services"] if not s.get("image")), arch["deployment"]["services"][0])
        return f"http://127.0.0.1:{app['ports'][0].split(':')[0] if app['ports'] else '8000'}"

    async def _smoke(self, url: str) -> int:
        a = self.cfg.get("apply", {})
        status = 0
        for _ in range(int(a.get("health_attempts", 30))):
            status = self.http_get(url + a.get("health_path", "/health"))
            if status == 200:
                break
            await asyncio.sleep(float(a.get("health_interval_s", 2)))
        return status

    def _rollback(self) -> str:
        previous = json.loads(self.last_applied_file.read_text(encoding="utf-8")) if self.last_applied_file.is_file() else None
        if previous and self.ws.git("cat-file", "-t", previous["commit"], check=False) == "commit":
            res, path = self._apply_commit(previous["commit"], f"rollback-{self.name}")
            self.ws.git("worktree", "remove", "--force", str(path), check=False)
            return f"rolled back to {previous['commit'][:8]}" if res.code == 0 else f"rollback to {previous['commit'][:8]} failed: {res.stderr[-300:]}"
        path = self.ws.checkout_worktree(self.store.read_artifact("infra")["commit"], f"rollback-{self.name}")
        try:
            infra_dir = self._infra_path(path)
            tfvars, _ = self._tfvars(infra_dir, placeholders=True)
            self._init(infra_dir)
            res = self._tf(["destroy", "-input=false", "-auto-approve", "-no-color"], infra_dir, "apply")
            tfvars.unlink(missing_ok=True)
        finally:
            self.ws.git("worktree", "remove", "--force", str(path), check=False)
        return "nothing applied before; removed the new resources" if res.code == 0 else f"removing the new resources failed: {res.stderr[-300:]}"

    async def apply(self, ctx: TaskContext) -> TaskOutcome:
        if skipped := self._skipped("S19b"):
            return skipped
        ok, why = docker_available(self.runner)
        if not ok:
            raise StageFailed(f"E4: apply needs a running Docker engine ({why}).")
        infra = self.store.read_artifact("infra")
        res, path = self._apply_commit(infra["commit"], f"apply-{self.name}")
        try:
            url = self._app_url(self._infra_path(path)) if res.code == 0 else ""
        finally:
            self.ws.git("worktree", "remove", "--force", str(path), check=False)
        status = await self._smoke(url) if res.code == 0 else 0
        report = {"commit": infra["commit"], "apply": "ok" if res.code == 0 else f"failed: {(res.stderr or res.stdout)[-600:]}",
                  "url": url, "health": status, "ok": res.code == 0 and status == 200}
        if not report["ok"]:
            report["rollback"] = self._rollback()
            self.store.write_artifact("infra_apply", report)
            raise StageFailed(f"apply or smoke test failed (health {status}); {report['rollback']}")
        self.last_applied_file.write_text(json.dumps({"commit": infra["commit"], "branch": self.infra_branch, "url": url}), encoding="utf-8")
        self.store.write_artifact("infra_apply", report)
        return TaskOutcome(artifacts={"infra_apply": report}, summary=f"applied {infra['commit'][:8]}; app healthy at {url}")

    # ---- wiring --------------------------------------------------------------------------------

    def executors(self) -> dict[str, Callable[[TaskContext], Any]]:
        return {"S16": self.delivery_decision, "S17": self.infra, "S18": self.cicd, "S19": self.apply_request, "S19b": self.apply}

    def router(self):
        table = self.executors()

        async def route(ctx: TaskContext) -> TaskOutcome:
            return await table[ctx.task.stage](ctx)
        return route

    def on_stage_approved(self, stage: str, decision: GateDecision | None) -> None:
        if not in_scope(self.scope(), stage, self.workflows) or (decision and decision.reviewer == "platform"):
            return
        docs = self.store.path / "docs"
        docs.mkdir(exist_ok=True)
        if stage == "S17":
            i = self.store.read_artifact("infra")
            folder = i.get("infra_dir") or self.infra_dir
            body = (f"# Infra\n\nBranch `{i['branch']}` at {i['commit'][:8]}; Terraform Docker provider in `{folder}`, "
                    f"local state at `{i['state_file']}`.\n\n"
                    f"Plan: {i['plan']}\n\nChecks: fmt {i['steps']['fmt']}, validate {i['steps']['validate']}, "
                    f"tflint {i['steps']['tflint']['status']}, checkov {i['steps']['checkov']['status']}\n"
                    + (f"\nE6 accepted by {i['e6']['accepted_by']}: {i['e6']['reason']}\n" if i.get("e6") else ""))
            (docs / "infra.md").write_text(body, encoding="utf-8")
            self.store.write_artifact("pr-infra", self._open_pr(i["branch"], f"infra: local Docker for {self.name}", body))
        elif stage == "S18":
            c = self.store.read_artifact("cicd")
            body = (f"# Pipelines\n\nBranch `{c['branch']}` at {c['commit'][:8]}.\n\n" + "".join(f"- {f}\n" for f in c["files"])
                    + f"\nactionlint: {c['actionlint']['status']}; dry run: {c['dry_run']['status']}\n")
            (docs / "pipelines.md").write_text(body, encoding="utf-8")
            self.store.write_artifact("pr-cicd", self._open_pr(c["branch"], f"ci: pipelines for {self.name}", body))


async def run_release_phase(release: Release, reviewer: GateService, store: RunStore, budget_usd: float = 3.0):
    from ..gates import RecordingGates
    from ..scheduler import Scheduler

    state = store.load_state()
    plan = release_plan(store.run_id, state.get("work_type", "new_development"), release.ws.topic, budget_usd)
    gates = RecordingGates(ReleaseGates(reviewer, store, config=release.cfg, layout=release.layout), store)
    release.gates = gates  # E6 goes through the same recorded gate service
    from platform_core.run_control import stop_requested_for

    return await Scheduler(plan, release.router(), gates, store=store, max_parallel=2, max_attempts=1,  # no second apply after a rollback
                           resume=True, stop_requested=stop_requested_for(store), on_stage_approved=release.on_stage_approved).run()
