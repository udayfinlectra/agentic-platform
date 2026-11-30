"""Stage S4: Architecture (blueprint §7.3, diagram 09).

A18 Architect: solution-architecture first, then data-modeling ∥ api-design ∥ security-architecture ∥
deployment-architecture. Merge with ids (EP-, THR- + SEC-TEST-, ADR-), the approved stack from
patterns/stack.yaml, an OpenAPI document generated from the endpoints, checks A01–A11, retries, G-ARCH.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import yaml

from governance.architecture_checks import check_architecture
from governance.urs_checks import failures

from ..gates import GateDecision
from ..runstore import RunStore, sha256_of
from ..scheduler import TaskContext, TaskOutcome
from ..skills import ROOT, SkillCatalog
from .base import SkillRunner, StageFailed, failed_with  # noqa: F401 - StageFailed is imported from here by callers
from .callers import AgentCaller
from .delta import architecture_delta, delta_summary, strip_refs

ARCHITECT = "a18-architect"
PARALLEL_SKILLS = ("data-modeling", "api-design", "security-architecture", "deployment-architecture")


def load_stack(path: Path | None = None) -> dict[str, Any]:
    """The approved stack: the run's edited stack (G-STACK) when its overlay is active, else patterns/stack.yaml."""
    from ..skills import current_overlay

    overlay = current_overlay()
    if path is None and overlay is not None and (overlay / "stack.yaml").exists():
        path = overlay / "stack.yaml"
    return yaml.safe_load((path or ROOT / "patterns" / "stack.yaml").read_text(encoding="utf-8"))


def openapi_document(arch: dict[str, Any], title: str) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    for ep in arch["endpoints"]:
        def schema(fields):
            return {"type": "object", "properties": {f: {"type": "string"} for f in fields}}
        op: dict[str, Any] = {
            "operationId": ep["id"], "summary": ep["summary"], "tags": [ep["component_id"]],
            "x-fr-refs": ep["fr_refs"], "x-auth": ep["auth"],
            "responses": {"200": {"description": "OK", "content": {"application/json": {"schema": schema(ep["response_fields"])}}}},
        }
        params = [p.strip("{}") for p in ep["path"].split("/") if p.startswith("{")]
        if params:
            op["parameters"] = [{"name": p, "in": "path", "required": True, "schema": {"type": "string"}} for p in params]
        if ep["request_fields"] and ep["method"] in ("POST", "PUT", "PATCH"):
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": schema(ep["request_fields"])}}}
        paths.setdefault(ep["path"], {})[ep["method"].lower()] = op
    return {"openapi": "3.1.0", "info": {"title": title, "version": "0.1.0"}, "paths": paths}


class ArchitectureStage(SkillRunner):
    def __init__(self, caller: AgentCaller, catalog: SkillCatalog | None = None, max_attempts: int = 2,
                 stack: dict[str, Any] | None = None, layout: dict[str, Any] | None = None):
        super().__init__(caller, catalog)
        self._max_attempts = max_attempts
        self._fixed_stack = stack
        self._fixed_layout = layout

    @property
    def stack(self) -> dict[str, Any]:
        """Read when the architect designs (not when the stage is created), so a stack edited at G-STACK is used."""
        return self._fixed_stack or load_stack()

    @property
    def layout(self) -> dict[str, Any]:
        """The run's repository layout (resolved when the run started), else the platform default."""
        if self._fixed_layout is not None:
            return self._fixed_layout
        from ..layout import current_layout

        return current_layout()

    def _base(self, urs, req, feedback, current=None) -> str:
        from governance.layout import prompt_block

        stack = {k: v for k, v in self.stack.items() if k != "module_roots"}  # the layout below says where code goes
        text = (f"<approved_stack>\n{yaml.safe_dump(stack, sort_keys=False)}</approved_stack>\n\n"
                f"<repository_layout>\n{prompt_block(self.layout)}\n</repository_layout>\n\n"
                f"<approved_urs_summary>\n{json.dumps({'title': urs['title'], 'actors': urs['actors']}, ensure_ascii=False)}\n"
                f"</approved_urs_summary>\n\n<approved_requirements>\n{json.dumps(req, ensure_ascii=False, indent=1)}\n"
                f"</approved_requirements>")
        if current:  # W2 enhancement: change the existing architecture, do not redesign it
            text += (f"\n\n<current_architecture>\n{json.dumps(strip_refs(current), ensure_ascii=False, indent=1)}\n</current_architecture>\n\n"
                     "This is an enhancement. Return the full updated architecture: keep existing component ids, module paths, "
                     "endpoint paths and tables unless the approved requirements need them changed; add what is new; map only the "
                     "approved requirements above (fr_refs/nfr_refs) to the components that implement them.")
        if feedback:
            text += f"\n\n<review_feedback>\n{feedback}\n</review_feedback>"
        return text

    async def design(self, urs, req, feedback, run_id, calls, current=None) -> tuple[dict[str, Any], float]:
        base = self._base(urs, req, feedback, current)
        solution, c0 = await self.run_skill(ARCHITECT, "solution-architecture", base, run_id, calls)
        with_components = f"{base}\n\n<components>\n{json.dumps(solution['components'], ensure_ascii=False, indent=1)}\n</components>"
        results = await asyncio.gather(*(self.run_skill(ARCHITECT, s, with_components, run_id, calls) for s in PARALLEL_SKILLS))
        (data, c1), (api, c2), (security, c3), (deployment, c4) = results
        arch = {
            "work_id": req["work_id"],
            "requirements_sha256": sha256_of(req),
            "stack": self.stack,
            "components": solution["components"],
            "app_entry": solution["app_entry"],
            "layout": self.layout,
            "data_model": data["entities"],
            "endpoints": [{"id": f"EP-{i:03d}", **ep} for i, ep in enumerate(api["endpoints"], 1)],
            "threats": [{"id": f"THR-{i:03d}", **t, "test_id": f"SEC-TEST-{i:03d}"} for i, t in enumerate(security["threats"], 1)],
            "deployment": deployment,
            "decisions": [{"id": f"ADR-{i:02d}", **d} for i, d in enumerate(solution["decisions"], 1)],
            "nfr_mapping": solution["nfr_mapping"],
        }
        return arch, c0 + c1 + c2 + c3 + c4

    async def run(self, urs: dict[str, Any], req: dict[str, Any], feedback: str | None = None, run_id: str | None = None,
                  current: dict[str, Any] | None = None):
        calls: list[str] = []
        cost, problems = 0.0, feedback
        roots = list(self.stack.get("module_roots", {}).values())
        for attempt in range(1, self._max_attempts + 1):
            arch, c = await self.design(urs, req, problems, run_id, calls, current)
            cost += c
            failed = failures(check_architecture(req, arch, roots))
            if not failed:
                return arch, openapi_document(arch, urs["title"]), attempt, round(cost, 6), calls
            problems = "The automated architecture checks failed:\n- " + "\n- ".join(failed)
        raise failed_with(f"Architecture not accepted after {self._max_attempts} attempts (E2). Last problems:\n{problems}",
                          {"architecture": locals().get("arch")}, cost)


def render_markdown(arch: dict[str, Any], title: str) -> str:
    out = [f"# Architecture: {title}", "", (f"Stack: {arch['stack'].get('name', '')}: {arch['stack'].get('backend', '')}; "
           f"{arch['stack'].get('database', '')}; {arch['stack'].get('frontend', '')}; {arch['stack'].get('runtime', '')}"), "",
           "## Components", "", "```mermaid", "flowchart LR"]
    out += [f'    {c["id"].replace("-", "")}["{c["name"]}<br/>{c["module_path"]}"]' for c in arch["components"]]
    out += [f'    {c["id"].replace("-", "")} --> {d.replace("-", "")}' for c in arch["components"] for d in c["depends_on"]]
    out += ["```", "", "| ID | Component | Kind | Module | Owns | Responsibility |", "|---|---|---|---|---|---|"]
    out += [f"| {c['id']} | {c['name']} | {c['kind']} | `{c['module_path']}` | {', '.join(c['fr_refs'])} | {c['responsibility']} |"
            for c in arch["components"]]
    out += ["", "## Data model", "", "```mermaid", "erDiagram"]
    for e in arch["data_model"]:
        out.append(f"    {e['table']} {{")
        out += [f"        {f['type']} {f['name']}{' PK' if f['primary_key'] else ''}{' FK' if f['type'] == 'foreign_key' else ''}"
                for f in e["fields"]]
        out.append("    }")
    out += [f"    {f['references'].split('.')[0]} ||--o{{ {e['table']} : \"{f['name']}\"" for e in arch["data_model"]
            for f in e["fields"] if f["type"] == "foreign_key"]
    out += ["```", "", "## API (see openapi.yaml)", "", "| ID | Method | Path | Summary | Auth | FRs |", "|---|---|---|---|---|---|"]
    out += [f"| {ep['id']} | {ep['method']} | `{ep['path']}` | {ep['summary']} | {ep['auth']} | {', '.join(ep['fr_refs'])} |"
            for ep in arch["endpoints"]]
    out += ["", "## Threat model", "", "| ID | STRIDE | Asset | Threat | Mitigation | Test |", "|---|---|---|---|---|---|"]
    out += [f"| {t['id']} | {t['stride']} | {t['asset']} | {t['threat']} | {t['mitigation']} | {t['test_id']} |" for t in arch["threats"]]
    out += ["", "## Deployment (Docker Compose)", "", "| Service | Image / build | Ports | Depends on | Env vars | Runs |",
            "|---|---|---|---|---|---|"]
    out += [f"| {s['name']} | {s['image'] or 'build ' + s['build_context']} | {', '.join(s['ports'])} | {', '.join(s['depends_on'])} | "
            f"{', '.join(s['env_vars'])} | {', '.join(s['component_ids'])} |" for s in arch["deployment"]["services"]]
    out += ["", "## NFR approach", "", "| NFR | Approach | Components |", "|---|---|---|"]
    out += [f"| {m['nfr_id']} | {m['approach']} | {', '.join(m['component_ids'])} |" for m in arch["nfr_mapping"]]
    out += ["", "## Decisions", ""]
    for d in arch["decisions"]:
        out += [f"### {d['id']}: {d['title']}", "", f"**Decision:** {d['decision']}", "", f"**Rationale:** {d['rationale']}", ""]
    return "\n".join(out) + "\n"


def architecture_executor(stage: ArchitectureStage, store: RunStore):
    async def execute(ctx: TaskContext) -> TaskOutcome:
        urs, req = store.read_artifact("urs_approved"), store.read_artifact("requirements_approved")
        current = None
        if store.load_state().get("work_type") == "enhancement" and (store.path / "artifacts" / "current_architecture.json").exists():
            current = store.read_artifact("current_architecture")
        arch, openapi, attempts, cost, _ = await stage.run(urs, req, feedback=ctx.feedback, run_id=ctx.run_id, current=current)
        artifacts = {"architecture": arch, "openapi": openapi}
        note = ""
        if current is not None:
            delta = architecture_delta(current, arch)
            artifacts["architecture_delta"] = delta
            note = f"; {delta_summary(delta)}"
        return TaskOutcome(cost_usd=cost, artifacts=artifacts, summary=(
            f"{len(arch['components'])} components, {len(arch['data_model'])} tables, {len(arch['endpoints'])} endpoints, "
            f"{len(arch['threats'])} threats, {len(arch['deployment']['services'])} services; attempts: {attempts}{note}"))
    return execute


class IntegrationApprovalGuard:
    """G-INT folded into G-ARCH: when the architecture has integration components, approval must name, for each,
    the provider, the data shared and the expected cost (decision.data["providers"][COMP-id]). Asked again otherwise.
    The person creates provider accounts, accepts terms and gets test keys; agents never do."""

    REQUIRED = ("provider", "data_shared", "cost")

    def __init__(self, inner, store: RunStore, gate: str = "G-ARCH", max_asks: int = 3):
        self._inner, self._store, self._gate, self._max_asks = inner, store, gate, max_asks

    def _missing(self, ids: list[str], providers: dict[str, Any]) -> list[str]:
        return [f"{cid}.{field}" for cid in ids for field in self.REQUIRED if not str((providers.get(cid) or {}).get(field, "")).strip()]

    async def request(self, req):
        from ..gates import GateDecision, GateRequest

        if req.gate != self._gate:
            return await self._inner.request(req)
        arch = self._store.read_artifact("architecture")
        ids = [c["id"] for c in arch["components"] if c["kind"] == "integration"]
        if not ids:
            return await self._inner.request(req)
        note = (f"\nG-INT: approving also approves the external providers for {', '.join(ids)}. Give provider, data_shared and cost "
                "for each. You create the provider accounts, accept their terms and obtain test-mode keys.")
        current = GateRequest(req.gate, req.stage, req.round, req.summary + note, req.artifacts, req.allowed, {**req.data, "integrations": ids})
        decision = None
        for _ in range(self._max_asks):
            decision = await self._inner.request(current)
            if decision.decision != "approve":
                return decision
            missing = self._missing(ids, decision.data.get("providers") or {})
            if not missing:
                return decision
            current = GateRequest(req.gate, req.stage, req.round, req.summary + note + f"\nStill missing: {', '.join(missing)}",
                                  req.artifacts, req.allowed, {**req.data, "integrations": ids, "missing": missing})
        return GateDecision("request_changes", reviewer=decision.reviewer if decision else "unknown",
                            comment="Provider approval incomplete (G-INT); clarify the integrations.")


def finalize_on_approval(store: RunStore):
    def finalize(stage: str, decision: GateDecision | None) -> None:
        if stage != "S4" or decision is None:
            return
        arch, openapi = store.read_artifact("architecture"), store.read_artifact("openapi")
        title = store.read_artifact("urs_approved")["title"]
        store.write_artifact("architecture_approved", arch)
        docs = store.path / "docs" / "architecture"
        docs.mkdir(parents=True, exist_ok=True)
        providers = decision.data.get("providers") or {}
        if providers:  # G-INT: provider approvals given at G-ARCH
            store.write_artifact("integration_approvals", {"approved_by": decision.reviewer, "providers": providers})
            lines = ["# Integration approvals (G-INT)", "", "| Component | Provider | Data shared | Cost |", "|---|---|---|---|"]
            lines += [f"| {cid} | {p.get('provider', '')} | {p.get('data_shared', '')} | {p.get('cost', '')} |" for cid, p in providers.items()]
            (docs / "integrations.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (docs / "overview.md").write_text(render_markdown(arch, title), encoding="utf-8")
        (docs / "openapi.yaml").write_text(yaml.safe_dump(openapi, sort_keys=False), encoding="utf-8")
        memory = store.path / "memory"
        memory.mkdir(exist_ok=True)
        (memory / "S4-architecture.md").write_text(
            f"# S4 Architecture\n\n- components: {', '.join(c['id'] + ' ' + c['name'] for c in arch['components'])}\n"
            f"- endpoints: {len(arch['endpoints'])}, threats: {len(arch['threats'])}\n- approved by: {decision.reviewer}\n"
            f"- comment: {decision.comment or '-'}\n", encoding="utf-8")
    return finalize
