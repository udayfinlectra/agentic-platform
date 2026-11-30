"""Edit or fix a design stage's output on the run page (S1 Intake, S2 URS, S3 Requirements, S4 Architecture, S5 Plan).

Edit and approve: while a stage waits at its gate, its output (the structured artifact later stages read) can be edited. Save
keeps an edit only when it passes the same contract and automated checks as the agents' output; the waiting gate request then
points at the edited version, and approving the gate continues with it.

Fix and retry: a stage that failed keeps its last attempt (StageFailed.last_outputs). It can be fixed by hand (Save) or by the
fixer agent (agent_fix: A23 output-fix gets the output, the problems and the person's comment). A fix that passes the checks
marks the gate request `fixed`, so Approve at the gate continues with it (gui_pipeline.stage_fixed).

Approving: Playground runs are approved with one click on the canvas (Langflow cannot resume them from outside); for runs started
through Langflow's API (Resume, Start fresh), approve_waiting() approves the waiting gate from here ("Save and approve").
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from governance.urs_checks import failures

EDITABLE: dict[str, str] = {"S1": "intake", "S2": "urs", "S3": "requirements", "S4": "architecture", "S5": "run_plan"}
FIXER = "a23-fixer"
CONTEXT = {"S1": ("repo_facts",), "S2": ("intake_approved",), "S3": ("urs_approved",), "S4": ("requirements_approved",),
           "S5": ("architecture_approved", "requirements_approved")}


def _read(store, name: str) -> Any:
    try:
        return store.read_artifact(name)
    except FileNotFoundError:
        return None


def _gate(stage: str) -> str:
    from .gui_pipeline import STAGES

    return STAGES[stage][0]


def _approved(store, stage: str) -> bool:
    from .gui_pipeline import STAGES

    return (store.path / "artifacts" / f"{STAGES[stage][2]}.json").exists()


def latest_request(store, stage: str) -> tuple[int, dict[str, Any] | None]:
    gate = _gate(stage)
    round_ = store.gate_rounds(gate)
    path = store.path / "approvals" / f"{gate}-request-r{round_}.json"
    if not round_ or not path.exists():
        return round_, None
    return round_, json.loads(path.read_text(encoding="utf-8"))


def status(store, stage: str) -> dict[str, Any]:
    """What the run page's editor needs: the output as JSON text, whether it can be edited or fixed now and why not, and for
    a failed stage the error and the problems its last attempt still has."""
    if stage not in EDITABLE:
        return {"editable": False, "reason": f"{stage} output is not edited here", "stage": stage}
    name = EDITABLE[stage]
    data = _read(store, name)
    gate = _gate(stage)
    round_, req = latest_request(store, stage)
    decided = bool(round_) and (store.path / "approvals" / f"{gate}-decision-r{round_}.json").exists()
    info = (req or {}).get("data") or {}
    if data is None:
        reason = "no output yet"
    elif _approved(store, stage):
        reason = "already approved: later stages use it"
    elif req is None or decided:
        reason = f"{gate} is not waiting for a decision"
    elif info.get("failed") and not info.get("fixable"):
        reason = "the stage failed before it produced an output: choose Rerun at the gate"
    else:
        reason = ""
    problems = check(store, stage, data) if data is not None and not reason and info.get("failed") and not info.get("fixed") else []
    return {"editable": not reason, "reason": reason, "stage": stage, "gate": gate, "artifact": name,
            "text": json.dumps(data, ensure_ascii=False, indent=2) if data is not None else "",
            "failed": bool(info.get("failed")), "fixed": bool(info.get("fixed")), "error": info.get("error", ""),
            "problems": problems, "edited": (store.load_state().get("edited") or {}).get(stage)}


def check(store, stage: str, data: Any) -> list[str]:
    """The problems an output has: the same contract and automated checks as the agents' output."""
    if not isinstance(data, dict):
        return ["the output must be a JSON object"]
    if stage == "S1":
        from governance.git_naming import GitRules

        from .stages.intake import check_intake

        facts = dict(_read(store, "repo_facts") or {})
        facts["memory"] = {"files": facts.get("memory_files", [])}
        facts.setdefault("open_hotfix_backmerges", [])
        try:
            return failures(check_intake(data, facts, GitRules.load(), str(data.get("topic_branch", ""))))
        except (KeyError, TypeError) as exc:
            return [f"intake is missing a field: {exc}"]
    if stage == "S2":
        from governance.urs_checks import check_urs

        return failures(check_urs(data))
    if stage == "S3":
        from governance.requirements_checks import check_requirements

        return failures(check_requirements(_read(store, "urs_approved") or {}, data))
    if stage == "S4":
        from governance.architecture_checks import check_architecture

        from .stages.architecture import load_stack

        roots = list((data.get("stack") or load_stack()).get("module_roots", {}).values())
        return failures(check_architecture(_read(store, "requirements_approved") or {}, data, roots))
    if stage == "S5":
        from .stages.plan import check_plan, derive_skeleton

        arch, req = _read(store, "architecture_approved") or {}, _read(store, "requirements_approved") or {}
        try:
            comps = {t["id"].split("-", 1)[1].upper() for t in data.get("tasks", [])}
            skeleton = derive_skeleton(arch, comps or None)
            refinement = {"tasks": [{"task_id": t["id"], "skills": t.get("skills", []), "budget_usd": float(t.get("budget_usd", 0))}
                                    for t in data.get("tasks", [])], "risks": [], "assumptions": []}
            return failures(check_plan(arch, req, data, skeleton, refinement))
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            return [f"the plan cannot be checked: {exc}"]
    return [f"{stage} is not editable"]


def save(store, stage: str, text: str, reviewer: str, how: str = "edited") -> dict[str, Any]:
    """Check and save an edited or fixed output; the waiting gate request then points at it, and a failed stage counts as
    fixed. Raises ValueError with the problems."""
    state = status(store, stage)
    if not state["editable"]:
        raise ValueError(f"{stage} cannot be edited now: {state['reason']}")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"not valid JSON: {exc}") from exc
    problems = check(store, stage, data)
    if problems:
        raise ValueError("the output does not pass the checks:\n- " + "\n- ".join(problems[:25]))
    name = EDITABLE[stage]
    digest = store.write_artifact(name, data)
    if stage == "S2" and _read(store, "urs_validation") is None:  # a URS fixed before the validator saw it
        store.write_artifact("urs_validation", {"verdict": "needs_clarification", "findings": [],
                                                "summary": f"Not reviewed by the validator: the URS was {how} on the run page."})
    if stage == "S4":  # the API document is generated from the architecture
        from .stages.architecture import openapi_document

        store.write_artifact("openapi", openapi_document(data, (_read(store, "urs_approved") or {}).get("title", "API")))
    gate = _gate(stage)
    round_, req = latest_request(store, stage)
    if req is not None:
        req["artifacts"] = {**(req.get("artifacts") or {}), name: digest}
        req["summary"] = (req.get("summary", "") + f"\n({how} on the run page by {reviewer})").strip()
        if (req.get("data") or {}).get("failed"):
            req["data"] = {**req["data"], "fixed": True, "fixed_by": reviewer, "how": how}
        (store.path / "approvals" / f"{gate}-request-r{round_}.json").write_text(json.dumps(req, ensure_ascii=False, indent=2),
                                                                                 encoding="utf-8")
    at = datetime.now(UTC).isoformat(timespec="seconds")
    store.update_state(edited={**(store.load_state().get("edited") or {}), stage: {"by": reviewer, "at": at, "how": how}})
    store.append_event({"event": "stage_output_edited", "stage": stage, "gate": gate, "artifact": name, "sha256": digest,
                        "reviewer": reviewer, "how": how})
    return {"saved": True, "stage": stage, "gate": gate, "artifact": name, "sha256": digest, "fixed": bool(state["failed"])}


async def agent_fix(store, stage: str, reviewer: str, comment: str = "", caller=None, attempts: int = 2) -> dict[str, Any]:
    """Fix with agent: A23 output-fix gets the output, the problems the checks found and the person's comment, and returns the
    corrected output; it is saved only when it passes the same checks (up to `attempts` tries). Returns {fixed, changes,
    problems, cost_usd}."""
    from .stages.base import SkillRunner

    state = status(store, stage)
    if not state["editable"]:
        raise ValueError(f"{stage} cannot be fixed now: {state['reason']}")
    output = json.loads(state["text"])
    problems = check(store, stage, output)
    if not problems and not comment.strip():
        return {"fixed": False, "changes": [], "problems": [], "cost_usd": 0.0, "note": "the output already passes the checks"}
    if caller is None:
        from .gui_pipeline import caller as default_caller

        caller = default_caller()
    runner, calls, cost = SkillRunner(caller), [], 0.0
    context = {name: _read(store, name) for name in CONTEXT.get(stage, ())}
    for _ in range(attempts):
        parts = [f"<stage>{stage}</stage>", "<problems>\n" + "\n".join(f"- {p}" for p in problems) + "\n</problems>",
                 f"<output>\n{json.dumps(output, ensure_ascii=False, indent=1)}\n</output>",
                 f"<context>\n{json.dumps(context, ensure_ascii=False)[:120_000]}\n</context>"]
        if comment.strip():
            parts.append(f"<person_comment>\n{comment.strip()}\n</person_comment>")
        result, c = await runner.run_skill(FIXER, "output-fix", "\n\n".join(parts), store.run_id, calls)
        cost += c
        candidate = result["output"]
        left = check(store, stage, candidate)
        if not left:
            save(store, stage, json.dumps(candidate, ensure_ascii=False), reviewer, how="fixed by the fixer agent")
            return {"fixed": True, "changes": result["changes"], "problems": [], "cost_usd": round(cost, 6)}
        output, problems = candidate, left
    return {"fixed": False, "changes": [], "problems": problems, "cost_usd": round(cost, 6)}


async def approve_waiting(store, stage: str, reviewer: str, client=None) -> dict[str, Any]:
    """Approve the stage's waiting canvas gate through Langflow (runs started by its API: Resume, Start fresh). A run started by
    typing in the Playground cannot be resumed from outside: then say where to click."""
    import os

    from .envfile import load_env
    from .langflow.client import LangflowClient
    from .run_control import flow_id_for

    gate = _gate(stage)
    state = store.load_state()
    job, flow = state.get("langflow_job"), flow_id_for(store.path.parent, state.get("run_settings") or {}, state)
    hint = f"Saved. Now click Approve at {gate} in the Playground (Langflow) to continue with it."
    if not job or not flow:
        return {"approved": False, "hint": hint}
    own = client is None
    if own:
        load_env()
        client = LangflowClient(os.environ.get("LANGFLOW_URL") or f"http://127.0.0.1:{os.environ.get('LANGFLOW_PORT', '7860')}")
    try:
        entry = next((p for p in await client.pending(flow) if str(p.get("job_id")) == str(job)), None)
        if entry is None:
            return {"approved": False, "hint": hint}
        await client.resume(str(job), entry["request_id"], "approve", f"{stage} saved and approved on the run page by {reviewer}")
        return {"approved": True, "gate": gate}
    finally:
        if own:
            await client.aclose()
