"""Logic behind the Langflow canvas nodes of the GUI agentic pipeline (flows `agentic-delivery-pipeline` and `agentic-bug-fix`).

Run Settings ─► Stage ─► Human Input gate ─(Approve)─► next Stage ─► ... ─► Phase ─► ...
                               ├─(Request Changes)─► Gate Outcome (stores the comment as feedback, ends the run)
                               └─(Reject)──────────► Gate Outcome (marks the run rejected)

Each node passes one JSON "pack" downstream: the run settings plus what the previous node produced. A Stage node first
records the approval of the gate it came through (decision data, e.g. answers or providers, is read from the resume request),
runs that stage's finalize step, then runs its own stage and writes the gate request. State lives in the run store
(runs/<run-id>/), exactly as in the terminal phases; running the flow again with the same Run ID continues: stages that
are already approved pass their gate automatically, and a stage sent back is reworked with the reviewer's comment.
Build, Deliver and Release run the whole phase; their own gates (G-BE, G-REVIEW, G-INFRA, ...) wait in the Approval Inbox and
are announced in the Playground chat as they open and are decided (ChatGates).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from platform_core.chat_format import for_chat

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUNS = str(ROOT / "runs")

# stage -> (gate, gate node id on the canvas, approved artifact that marks the stage done)
STAGES: dict[str, tuple[str, str, str]] = {
    "S1": ("G-INTAKE", "gate_s1", "intake_approved"),
    "S2": ("G-URS", "gate_s2", "urs_approved"),
    "S3": ("G-REQ", "gate_s3", "requirements_approved"),
    "S3b": ("G-STACK", "gate_s3b", "stack_and_skills_approved"),
    "S3c": ("G-BRAND", "gate_s3c", "brand_approved"),
    "S4": ("G-ARCH", "gate_s4", "architecture_approved"),
    "S5": ("G-PLAN", "gate_s5", "run_plan_approved"),
    "S2b": ("G-BUG", "gate_s2b", "bug_investigation_approved"),
    "S7b": ("G-FIX", "gate_s7b", "fix_approved"),
}
PHASES: dict[str, tuple[str, str, str]] = {  # phase -> (gate after it, gate node id, done marker in run state)
    "build": ("", "", "build_done"),  # its stage gates (G-UX, G-BE, ...) are the review; Deliver follows directly
    "deliver": ("G-MERGE", "gate_deliver", "deliver_done"),
    "release": ("", "", "release_done"),
}
AGENTS = {"S1": "a11-intake", "S2": "a01-urs-author", "S3": "a03-requirements", "S3b": "platform", "S3c": "a22-brand", "S4": "a18-architect", "S5": "a00-planner",
          "S2b": "a14-bug-investigator", "S7b": "a05-backend"}


# ---- shared helpers (plain functions, tested without Langflow) ---------------------------------


TAG_START, TAG_END = "⟦agentic ", "⟧"
NEXT_STEP = {"G-INTAKE": "Check the work type, branch name and scope.", "G-URS": "Check the requirements; open questions approved "
             "without an answer keep the author's assumption.", "G-REQ": "Check that FRs, NFRs and acceptance criteria cover the URS.",
             "G-STACK": "Check the stack and the skills; change them in the Approval Inbox (Stack & skills) before approving.",
             "G-ARCH": "Check components, data, API, threats and deployment.", "G-PLAN": "Check tasks, file scopes and the budget.",
             "G-MERGE": "Merge the pull request into development first.", "G-BUG": "Check the reproduction, root cause and fix plan.",
             "G-FIX": "Check the fix stays in scope and the failing test passes.",
             "G-BRAND": "Choose a concept (or check your own files) on the run page, Outputs -> S3c Logo & brand, before approving."}


def pack_text(pack: dict[str, Any]) -> str:
    """What a gate card shows: a readable review, then one short tag line the next node reads. Run settings and artifact
    hashes are not repeated: they live in the run store (state.json, approvals/<gate>-request-r<n>.json)."""
    run = pack["run"]
    tag = {"run_id": run["run_id"]}
    if run.get("runs_dir") and Path(run["runs_dir"]) != Path(DEFAULT_RUNS):
        tag["runs_dir"] = run["runs_dir"]
    tag.update({k: pack[k] for k in ("stage", "gate", "round", "skipped", "failed") if k in pack})
    if "stage" not in pack:  # Run Settings -> first stage
        return f"Run {run['run_id']} · {run['work_type']} · {run['need'][:200]}\n\n{TAG_START}{json.dumps(tag)}{TAG_END}"
    lines = [f"{pack.get('gate') or pack['stage']} · {pack['stage']} · run {run['run_id']}" + (f" · round {pack['round']}" if pack.get("round", 1) > 1 else ""),
             "", pack.get("summary", "")]
    if pack.get("gate") in NEXT_STEP and not pack.get("skipped"):
        lines += ["", f"To review: {NEXT_STEP[pack['gate']]}"]
    if pack.get("artifact_dir"):
        lines += [f"Documents: {Path(pack['artifact_dir']).parent / 'docs'} · artifacts: {pack['artifact_dir']}"]
    if pack.get("cost_usd") and "Tokens and cost" not in pack.get("summary", ""):
        lines += [f"Cost of this stage: ${pack['cost_usd']:.2f}"]
    return "\n".join(lines) + f"\n\n{TAG_START}{json.dumps(tag)}{TAG_END}"


def read_pack(text: str) -> dict[str, Any]:
    """The pack from the previous node: the tag line of pack_text() (run settings from the run store), or plain JSON."""
    text = text or ""
    if TAG_START in text:
        tag = json.loads(text.rsplit(TAG_START, 1)[1].split(TAG_END, 1)[0])
        tag["runs_dir"] = tag.get("runs_dir") or DEFAULT_RUNS
        from platform_core.runstore import RunStore

        store = RunStore(Path(tag["runs_dir"]), tag["run_id"])
        run = {**store.load_state().get("run_settings", {}), "run_id": tag["run_id"], "runs_dir": tag["runs_dir"]}
        pack = {"run": run, **{k: v for k, v in tag.items() if k not in ("run_id", "runs_dir")}}
        if pack.get("gate") and pack.get("stage"):
            req = store.path / "approvals" / f"{pack['gate']}-request-r{pack.get('round', 1)}.json"
            if req.exists():
                pack["artifacts"] = json.loads(req.read_text(encoding="utf-8")).get("artifacts", {})
        return pack
    try:
        pack = json.loads(text or "{}")
    except ValueError as exc:
        raise ValueError("expected the output of the previous agentic node") from exc
    if "run" not in pack:
        raise ValueError("the input is not an agentic pack; connect this node after Run Settings or a gate")
    return pack


NEW_PRODUCT = ("new_development",)


def apps_dir(runs_dir: str | Path | None = None) -> Path | None:
    """Where new products go when Run Settings leaves Repository empty: AGENTIC_APPS_DIR, else <platform's parent>/agentic-apps
    when the runs folder is inside the platform (an application inside the platform folder would pick up the platform's own
    pytest and ruff settings), else None: next to the run (runs/<run-id>/app)."""
    import os

    configured = os.environ.get("AGENTIC_APPS_DIR", "").strip()
    if configured:
        return Path(configured)
    runs = Path(runs_dir or DEFAULT_RUNS).resolve()
    return ROOT.parent / "agentic-apps" if runs == ROOT or ROOT in runs.parents else None


def default_repo(run: dict[str, Any]) -> str:
    """Where a new product is created when Run Settings leaves Repository empty: a folder of the run's own, outside the
    platform folder (apps_dir())."""
    apps = apps_dir(run.get("runs_dir"))
    return str(apps / run["run_id"] if apps else Path(run.get("runs_dir") or DEFAULT_RUNS) / run["run_id"] / "app")


def target_repo(run: dict[str, Any], previous: dict[str, Any] | None = None) -> str:
    """The run's target repository: Run Settings' Repository, else the one this run already used, else (new development)
    default_repo(). Enhancements and fixes change an existing product, so they need it set before anything runs."""
    repo = str(run.get("repo") or "").strip() or str((previous or {}).get("repo") or "").strip()
    if repo:
        return repo
    if run.get("work_type", "new_development") in NEW_PRODUCT:
        return default_repo(run)
    raise ValueError(f"{run.get('work_type')} changes an existing product: set Repository in Run Settings to its folder, then run "
                     f"the flow again with Run ID {run['run_id']}")


def store_for(run: dict[str, Any]):
    from platform_core.runstore import RunStore

    root = Path(run.get("runs_dir") or DEFAULT_RUNS)
    if (root / run["run_id"]).exists():
        return RunStore(root, run["run_id"])
    return RunStore.create(root, run["run_id"], need=run["need"], work_type=run["work_type"], topic_branch=run.get("topic", ""))


def has(store, artifact: str) -> bool:
    return (store.path / "artifacts" / f"{artifact}.json").exists()


def injected_decision(graph, gate_node: str) -> dict[str, Any]:
    decisions = getattr(graph, "human_input_decisions", None) if graph is not None else None
    if not isinstance(decisions, dict):
        return {}
    return decisions.get(f"{gate_node}:{getattr(graph, 'run_id', '') or ''}") or {}


def auto_approve(graph, gate_node: str) -> None:
    """Let an already-approved stage pass its gate without pausing (when the flow is run again to continue)."""
    if graph is None:
        return
    if not isinstance(getattr(graph, "human_input_decisions", None), dict):
        graph.human_input_decisions = {}
    graph.human_input_decisions[f"{gate_node}:{getattr(graph, 'run_id', '') or ''}"] = {"action_id": "approve", "auto": True}


def caller():
    from platform_core.llm import default_gateway
    from platform_core.stages.callers import GatewayCaller

    return GatewayCaller(default_gateway())


def bugfix_for(store, run: dict[str, Any], llm=None):
    from platform_core.phases import worktree_root_default
    from platform_core.stages.bugfix import BugFix

    return BugFix(llm or caller(), store, run["repo"], run["need"], hint=run["work_type"], worktree_root=worktree_root_default(run["repo"]))


def finalize(stage: str, store, run: dict[str, Any], decision, llm=None) -> None:
    """The step the scheduler runs when a stage's gate is approved."""
    from platform_core import overrides
    from platform_core.stages import architecture, brand, intake, plan, requirements, urs

    hooks = {"S1": intake.finalize_on_approval, "S2": lambda st: urs.finalize_on_approval(st, allow_unanswered=True),
             "S3": requirements.finalize_on_approval, "S3b": overrides.finalize_on_approval, "S3c": brand.finalize_on_approval,
             "S4": architecture.finalize_on_approval, "S5": plan.finalize_on_approval}
    if run.get("work_type") in ("bug_fix", "hot_fix") and stage in ("S1", "S2b", "S7b"):
        bugfix_for(store, run, llm).on_stage_approved(stage, decision)
        if stage == "S7b":
            store.write_artifact("fix_approved", {"approved_by": decision.reviewer})
        return
    hooks[stage](store)(stage, decision)


def record_previous(pack: dict[str, Any], graph, llm=None) -> None:
    """Coming out of a gate's Approve branch: write the decision record and run the previous stage's finalize step."""
    from platform_core.gates import GateDecision

    prev = pack.get("stage")
    if not prev or pack.get("skipped"):
        return
    if pack.get("failed") and not stage_fixed(pack):
        gate = STAGES[prev][0] if prev in STAGES else prev
        raise FailedStageApproval(f"{prev} failed, so there is nothing to approve at {gate} yet. Fix it on the run page (Fix with "
                                  f"agent, or edit it) and approve again, or run the flow again with Run ID "
                                  f"{pack['run']['run_id']} and choose Rerun at {gate}.")
    run, store = pack["run"], store_for(pack["run"])
    gate, node = (STAGES[prev][0], STAGES[prev][1]) if prev in STAGES else (PHASES[prev][0], PHASES[prev][1])
    if not gate:
        return
    round_ = pack.get("round", 1)
    approvals = store.path / "approvals" / f"{gate}-decision-r{round_}.json"
    if approvals.exists():  # this round was already decided and finalized; a reworked stage comes back with round + 1
        return
    raw = injected_decision(graph, node)
    decision = GateDecision("approve", reviewer=str(raw.get("reviewer") or "langflow"), comment=str(raw.get("comment") or ""),
                            data={k: v for k, v in raw.items() if k not in ("action_id", "reviewer", "comment", "auto")})
    record = {"decision": "approve", "reviewer": decision.reviewer, "comment": decision.comment, "artifacts": pack.get("artifacts", {}),
              "data": decision.data, "via": "langflow"}
    if prev == "S3c":  # finalize first: an approve it refuses (no concept chosen, unusable files) leaves no approve record
        finalize(prev, store, run, decision, llm)
        store.write_gate_decision(gate, round_, record)
    else:
        store.write_gate_decision(gate, round_, record)
        if prev in STAGES:
            finalize(prev, store, run, decision, llm)
    store.append_event({"event": "gate_decided", "gate": gate, "stage": prev, "decision": "approve", "via": "langflow"})


EXPECTED_CALLS = {"S1": 2, "S2": 4, "S3": 3, "S3b": 1, "S3c": 1, "S4": 5, "S5": 1, "S2b": 2, "S7b": 1}  # agent calls in one clean attempt

# ---- tokens and cost (from the gateway's ledger, runs/ledger.jsonl) ---------------------------------

AGENT_STAGE = {"a22-brand": "S3c", "a11-intake": "S1", "a13-context": "S1", "a01-urs-author": "S2", "a02-urs-validator": "S2", "a03-requirements": "S3",
               "a18-architect": "S4", "a00-planner": "S5", "a14-bug-investigator": "S2b", "a04-ux": "build", "a05-backend": "build",
               "a06-middleware": "build", "a07-ui": "build", "a09-test": "build", "a19-integration": "build", "a08-code-review": "deliver",
               "a10-devops": "deliver", "a17-local-runner": "deliver", "a20-security": "deliver", "a21-performance": "deliver",
               "w5-infra": "release", "w6-cicd": "release"}


SUB_RUNS = ("build", "delivery", "release", "fix")  # scheduler run ids of the phases: <run-id>-<sub>
PHASE_SUB_RUN = {"build": "build", "deliver": "delivery", "release": "release", "S7b": "fix"}


def mark_running(store, stage: str) -> None:
    """The stage or phase is running now (the run page and Inbox show it in progress)."""
    from datetime import UTC, datetime

    store.update_state(running={"stage": stage, "since": datetime.now(UTC).isoformat(timespec="seconds")})


def mark_finished(store, stage: str, error: BaseException | None = None) -> None:
    from datetime import UTC, datetime

    state = store.load_state()
    changes: dict[str, Any] = {}
    if (state.get("running") or {}).get("stage") == stage:
        changes["running"] = None
    if error is not None:
        changes["failed_at"] = {"stage": stage, "error": str(error)[:400], "at": datetime.now(UTC).isoformat(timespec="seconds")}
    elif (state.get("failed_at") or {}).get("stage") == stage:
        changes["failed_at"] = None
    if changes:
        store.update_state(**changes)


def read_ledger(runs_dir: str | Path, run_id: str, since: str | None = None) -> list[dict[str, Any]]:
    path = Path(runs_dir) / "ledger.jsonl"
    if not path.exists():
        return []
    ids = {run_id, *(f"{run_id}-{sub}" for sub in SUB_RUNS)}  # the phases log their calls under these ids
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("run_id") in ids and (since is None or str(rec.get("ts", "")) >= since):
            out.append(rec)
    return out


def phase_usage(store, phase: str, since: str | None = None) -> str:
    """Tokens and cost of a whole phase (its sub-run <run-id>-build|delivery|release|fix, every attempt, resumes included); when
    only part of it ran now, also what this part cost. A send back's rebuild is counted with Build."""
    sub = f"{store.run_id}-{PHASE_SUB_RUN.get(phase, phase)}"
    records = [r for r in read_ledger(store.path.parent, store.run_id) if r.get("run_id") == sub]
    total = usage_of(records)
    now = usage_of([r for r in records if since and str(r.get("ts", "")) >= since]) if since else total
    text = fmt_usage(total)
    return text if now["calls"] == total["calls"] else f"{text} (this time: {fmt_usage(now)})"


def usage_of(records: list[dict[str, Any]]) -> dict[str, Any]:
    u = {"calls": len(records), "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cost": 0.0}
    for r in records:
        use = r.get("usage") or {}
        u["input"] += int(use.get("input_tokens") or 0)
        u["output"] += int(use.get("output_tokens") or 0)
        u["cache_read"] += int(use.get("cache_read_tokens") or 0)
        u["cache_write"] += int(use.get("cache_write_tokens") or 0)
        u["cost"] += float(r.get("cost_usd") or 0)
    u["cost"] = round(u["cost"], 4)
    return u


def fmt_usage(u: dict[str, Any]) -> str:
    return (f"{u['calls']} agent calls · {u['input']:,} input + {u['output']:,} output tokens"
            + (f" (cache {u['cache_read']:,} read / {u['cache_write']:,} written)" if u["cache_read"] or u["cache_write"] else "")
            + f" · ${u['cost']:.2f}")


def usage_table(store, kind: str = "delivery") -> str:
    """Tokens and cost per stage for the whole run (every round and retry), with the total."""
    records = read_ledger(store.path.parent, store.run_id)
    if not records:
        return "**Tokens and cost**: no agent calls yet."
    stage_of = dict(AGENT_STAGE)
    if kind == "bugfix":
        stage_of.update({"a05-backend": "S7b", "a07-ui": "S7b"})
    rows = []
    for stage in [*PLAN_STAGES[kind], "other"]:
        mine = [r for r in records if stage_of.get(r.get("agent_id"), "other") == stage]
        if mine:
            u = usage_of(mine)
            rows.append(f"| {stage} {TITLES.get(stage, '')} | {u['calls']} | {u['input']:,} | {u['output']:,} | "
                        f"{u['cache_read']:,} / {u['cache_write']:,} | ${u['cost']:.2f} |")
    t = usage_of(records)
    rows.append(f"| **Total** | **{t['calls']}** | **{t['input']:,}** | **{t['output']:,}** | {t['cache_read']:,} / {t['cache_write']:,} | **${t['cost']:.2f}** |")
    return ("**Tokens and cost** (all rounds and retries)\n\n| Stage | Calls | Input tokens | Output tokens | Cache read / written | Cost |\n"
            "|---|---|---|---|---|---|\n" + "\n".join(rows))


def bar(done: float, total: float, width: int = 10) -> str:
    frac = 0 if total <= 0 else max(0.0, min(1.0, done / total))
    full = round(frac * width)
    return f"{'▓' * full}{'░' * (width - full)} {round(frac * 100)}%"


def stage_done(store, stage: str, state: dict[str, Any] | None = None) -> bool:
    """Whether a stage of the run plan is done: its approved artifact (a gated stage) or its done marker (a phase). S3c also
    counts as done for a run that passed it without a brand_approved: one from before S3c existed or on a flow without the
    S3c node (architecture_approved exists), or one with Logo and brand = None that is past G-STACK."""
    state = store.load_state() if state is None else state
    if stage not in STAGES:
        return bool(state.get(PHASES[stage][2]))
    if has(store, STAGES[stage][2]):
        return True
    if stage == "S3c":
        from platform_core.stages.brand import mode_of

        return has(store, "architecture_approved") or (mode_of(brand_settings(store, {})) == "none"
                                                         and has(store, "stack_and_skills_approved"))
    return False


def overall_progress(store, kind: str, current: str | None = None) -> str:
    stages = PLAN_STAGES[kind]
    state = store.load_state()
    done = sum(1 for s in stages if stage_done(store, s, state))
    now = f" · now {current} {TITLES.get(current, '')}".rstrip() if current else ""
    return f"Overall {bar(done, len(stages))} · {done} of {len(stages)} stages done{now}"


class ProgressCaller:
    """Wraps an agent caller: after every agent call, reports (skill, calls so far) so the stage can show its progress."""

    def __init__(self, inner, on_call):
        self._inner, self._on_call, self.calls = inner, on_call, 0

    async def call(self, agent_id, system, user, schema, run_id):
        result = await self._inner.call(agent_id, system, user, schema, run_id)
        self.calls += 1
        skill = system.split("# Skill: ", 1)[1].split("\n", 1)[0].strip() if "# Skill: " in system else agent_id
        try:
            await self._on_call(skill, self.calls)
        except Exception:  # noqa: BLE001, S110 - progress display must never fail a stage
            pass
        return result


def stage_progress_line(stage: str, skill: str, calls: int) -> str:
    expected = EXPECTED_CALLS.get(stage, 1)
    attempt = (calls - 1) // expected + 1
    pct_calls = calls - (attempt - 1) * expected
    return (f"{stage} {TITLES.get(stage, '')} {bar(min(pct_calls, expected) * 0.95, expected)} · {skill} done"
            + (f" · attempt {attempt} (retrying after the checks)" if attempt > 1 else ""))


async def run_stage(stage: str, run: dict[str, Any], llm=None, on_progress=None) -> dict[str, Any]:
    """Run one stage like the scheduler would: executor, artifacts, gate request. Returns the pack for its gate.
    on_progress(text): called after every agent call with a progress line for the Playground.
    The run's Stack & skills edits (runs/<id>/overrides) are active while the stage runs."""
    from platform_core.skills import reset_overlay, use_overlay

    store = store_for(run)
    token = use_overlay(store.path / "overrides")
    mark_running(store, stage)
    error: BaseException | None = None
    try:
        return await _run_stage(stage, run, llm, on_progress)
    except BaseException as exc:
        error = exc
        raise
    finally:
        mark_finished(store, stage, error)
        reset_overlay(token)


def inbox_url() -> str:
    import os

    return os.environ.get("AGENTIC_INBOX_URL", "http://127.0.0.1:7870")


# ---- phase gates in the Playground chat ------------------------------------------------------------
# Build, Deliver and Release (also Deliver in the bug-fix flow) run as one node; their own gates (a varying number, several
# open at once), the budget gate E1 and E6 cannot be canvas Human Input nodes. They are decided in the run page's Approvals tab
# or the Approval Inbox, and announced in the chat here: "waiting" from inside the gate chain (after gates.yaml narrowed the
# options, once the Inbox request exists), the choice from outside the role check (a refused decision is said as such).

PHASE_GATE_HINTS = {
    "G-UX": "Check the screens cover the component's requirements and every action calls an existing endpoint.",
    "G-BE": "Check the backend endpoints, models and migrations; the owner of the app entry must have written it.",
    "G-INTB": "Check the integration adapter, its provider, the data shared and the cost.",
    "G-MW": "Check sign-in, roles and the threat mitigations of the middleware.",
    "G-UI": "Check the screens and that they call the API through the client.",
    "G-TESTS": "Check every acceptance criterion and security threat has a test.",
    "G-REVIEW": "Check the review findings; waive major/minor with a reason, or send back to Build.",
    "G-TESTRUN": "Check the test results and any bug-fix rounds; while tests fail there is no Approve.",
    "G-PACKAGE": "Check the Dockerfile, compose.yaml and .env.example (names only, no values).",
    "G-SECURITY": "Check the security tests, scanners and image scans.",
    "G-PERF": "Check the performance targets; accepting a miss needs a reason.",
    "G-LOCAL": "Try the product at the local URL; local-run fixes by the bug-fix agent are listed.",
    "G-PR": "Check the pull request text and evidence.",
    "G-DELIVERY": "Choose what to deliver (infra, CI/CD, both or skip) and the target.",
    "G-INFRA": "Check the Terraform plan.",
    "G-CICD": "Check the CI/CD pipeline.",
    "G-APPLY": "Check the plan before it is applied.",
    "E1": "The budget is used up: raise it by an amount, or stop the run.",
    "E2": "A task failed after its retries: retry it (add a comment to guide the agents), or stop the phase.",
    "E6": "A destructive infrastructure change: accept only with a reason, or send it back for a plan that keeps the resources.",
}
DECISION_WORDS = {"approve": "Approve", "request_changes": "Request changes", "reject": "Reject", "raise_budget": "Raise budget",
                  "stop": "Stop", "send_back": "Send back to Build", "accept": "Accept", "retry": "Retry"}
SEND_BACK_WORDS = {"E6": "Send back (new Terraform plan)"}  # E6 sends the plan back to the infra agent, not to Build


def decision_word(gate: str, decision: str) -> str:
    return SEND_BACK_WORDS.get(gate, DECISION_WORDS["send_back"]) if decision == "send_back" else DECISION_WORDS.get(decision, decision)


def _quote(text: str, limit: int = 400) -> str:
    cut = text if len(text) <= limit else text[:limit].rstrip() + " …"
    return "\n".join(f"> {line}" for line in cut.splitlines() or [""])


def phase_gate_message(run_id: str, req, decision=None, limit: int = 1500, refused: str | None = None,
                       withdrawn: bool = False, item: str = "") -> tuple[str, str]:
    """(title, Markdown text) of the chat message for a phase gate that is waiting (decision None), was decided (the reviewer's
    choice), whose decision was refused (refused = the reason), or that stopped waiting because the phase ended (withdrawn)."""
    where = " · ".join(x for x in (req.stage, f"round {req.round}" if req.round > 1 else "") if x)
    at = f" ({where})" if where else ""
    if withdrawn:
        return f"{req.gate} withdrawn", f"**{req.gate} is no longer waiting**{at}: the phase stopped before it was decided."
    if decision is None:
        summary = req.summary if len(req.summary) <= limit else req.summary[:limit].rstrip() + " …"
        page = f"{inbox_url()}/outputs?run={run_id}&tab=approvals"
        lines = [f"**{req.gate} is waiting for your decision**{at}", "", summary]
        if req.gate in PHASE_GATE_HINTS:
            lines += ["", f"To review: {PHASE_GATE_HINTS[req.gate]}"]
        options = " · ".join(decision_word(req.gate, a) for a in req.allowed)
        if item:  # one click from the chat: a page with only this gate and its buttons
            link = f"**[Decide {req.gate} now]({inbox_url()}/gate?id={run_id}/{item})**"
            lines += ["", f"{link} ({options}), or in the run page's Approvals tab: {page}"]
        else:
            lines += ["", f"Decide in the run page's Approvals tab: {page} (or the Approval Inbox {inbox_url()}). Options: {options}."]
        start = r"`.\.venv\Scripts\python.exe -m platform_core.inbox` in D:\GIT\agentic-platform"
        lines += ["", f"The page needs the Approval Inbox running ({inbox_url()}; start it with {start})."]
        return f"{req.gate} waiting", "\n".join(lines)
    word = decision_word(req.gate, decision.decision)
    who = decision.reviewer or "the reviewer"
    if refused is not None:
        return f"{req.gate} refused", f"**{req.gate}: {who}'s choice ({word}) was refused**{at}: {refused[:400]}"
    extra = f" (+${float(decision.data.get('amount') or 0):.2f})" if decision.decision == "raise_budget" else ""
    tasks = decision.data.get("tasks") or []
    if decision.decision == "send_back" and tasks and req.gate in ("G-REVIEW", "G-TESTRUN"):
        extra += f": {', '.join(tasks)}"
    text = f"**{req.gate}: {who} chose {word}**{extra}{at}"
    if decision.comment:
        text += "\n\n" + _quote(decision.comment)
    return f"{req.gate}: {word}", text


class ChatGates:
    """GateService wrappers for the phases that tell the Playground chat about each gate; posting is best effort and never
    delays, changes or fails a decision.

    announce="waiting" (inside the gate chain, around the Inbox): the Inbox request is written first, then "<gate> waiting" is
    posted with the options gates.yaml left; a phase that stops meanwhile posts "<gate> withdrawn".
    announce="decided" (outside the role check): "<gate>: <who> chose <decision>" once the inner layers accepted it, or
    "<gate> refused" with the reason when they did not (the error still goes up)."""

    def __init__(self, inner, run_id: str, notify, announce: str = "waiting", source: ChatGates | None = None):
        self._inner, self._run_id, self._notify, self._announce, self._source = inner, run_id, notify, announce, source
        self.decisions: dict[tuple, Any] = {}  # (gate, stage, round) -> what the Inbox answered (read by the "decided" layer)

    async def _say(self, req, **kwargs) -> None:
        try:
            await self._notify(*phase_gate_message(self._run_id, req, **kwargs))
        except Exception:  # noqa: BLE001, S110 - the chat display must never affect a decision
            pass

    async def request(self, req):
        import asyncio

        if self._announce == "decided":
            try:
                decision = await self._inner.request(req)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                last = self._source.decisions.get((req.gate, req.stage, req.round)) if self._source else None
                if last is not None:
                    await self._say(req, decision=last, refused=str(exc))
                raise
            await self._say(req, decision=decision)
            return decision
        pending = asyncio.ensure_future(self._inner.request(req))
        await asyncio.sleep(0)  # the Inbox writes its request before its first wait: the gate exists before the chat says so
        try:
            if not pending.done():
                await self._say(req, item=getattr(self._inner, "stems", {}).get((req.gate, req.stage, req.round), ""))
            decision = await pending
        except asyncio.CancelledError:
            pending.cancel()
            asyncio.ensure_future(self._say(req, withdrawn=True))  # fire and forget: the phase is being cancelled
            raise
        self.decisions[(req.gate, req.stage, req.round)] = decision
        return decision


async def _run_stage(stage: str, run: dict[str, Any], llm=None, on_progress=None) -> dict[str, Any]:
    from platform_core import overrides
    from platform_core.scheduler import TaskContext, TaskSpec
    from platform_core.stages import architecture, intake, plan, requirements, urs

    llm = llm or caller()
    if on_progress is not None:
        async def report(skill: str, calls: int) -> None:
            await on_progress(stage_progress_line(stage, skill, calls))
        llm = ProgressCaller(llm, report)
    store = store_for(run)
    gate = STAGES[stage][0]
    feedback = store.load_state().get("feedback", {}).get(stage)
    if stage == "S1":
        execute = intake.intake_executor(intake.IntakeStage(llm), store, run["need"], run.get("repo") or None, hint=run["work_type"])
    elif stage == "S2":
        context = intake.context_text(store.read_artifact("intake_approved")) if has(store, "intake_approved") else ""
        execute = urs.urs_executor(urs.URSStage(llm), run["need"], context)
    elif stage == "S3b":
        execute = overrides.stack_executor(store)
    elif stage == "S3c":
        from platform_core.stages import brand

        execute = brand.brand_executor(brand.BrandStage(llm), store, brand_settings(store, run))
    elif stage == "S3":
        execute = requirements.requirements_executor(requirements.RequirementsStage(llm), store)
    elif stage == "S4":
        execute = architecture.architecture_executor(architecture.ArchitectureStage(llm), store)
    elif stage == "S5":
        execute = plan.plan_executor(plan.PlanStage(llm), store, budget=float(run.get("build_budget") or 10.0))
    else:
        fix = bugfix_for(store, run, llm)
        execute = fix.investigate if stage == "S2b" else fix.fix
    from datetime import UTC, datetime

    started = datetime.now(UTC).isoformat()
    outcome = await execute(TaskContext(store.run_id, TaskSpec(stage.lower(), stage, AGENTS[stage]), 1, feedback))
    usage = usage_of(read_ledger(store.path.parent, store.run_id, since=started))  # this stage, this round (all its retries)
    hashes = {name: store.write_artifact(name, data) for name, data in outcome.artifacts.items()}
    round_ = store.gate_rounds(gate) + 1
    summary = f"{stage} {gate}: {outcome.summary}" + (f"\n(reworked with your comment: {feedback})" if feedback else "")
    summary += f"\nTokens and cost of this stage: {fmt_usage(usage)}"
    if stage == "S2" and outcome.artifacts.get("urs", {}).get("open_questions"):
        n = len(outcome.artifacts["urs"]["open_questions"])
        summary += (f"\nApprove accepts the URS assumptions for the {n} open question(s) (recorded as not answered). To answer "
                    "them, send answers in the resume request or use the Approval Inbox.")
    data = {}
    if stage == "S3c" and "brand" in outcome.artifacts:  # the run page shows the concepts or files from this request too
        from platform_core.stages import brand

        data = brand.gate_data(outcome.artifacts["brand"])
        summary += f"\nRun page: {inbox_url()}/outputs?run={store.run_id}#S3c"
    store.write_gate_request(gate, round_, {"stage": stage, "summary": summary, "artifacts": hashes,
                                            "allowed": ["approve", "request_changes", "reject"], "data": data, "via": "langflow"})
    state = store.load_state()
    store.update_state(feedback={k: v for k, v in state.get("feedback", {}).items() if k != stage},
                       spent_usd=round(float(state.get("spent_usd", 0)) + outcome.cost_usd, 6))
    return {"run": {**run, "topic": store.load_state().get("topic_branch", run.get("topic", ""))}, "stage": stage, "gate": gate,
            "round": round_, "summary": summary, "artifacts": hashes, "artifact_dir": str(store.path / "artifacts"),
            "cost_usd": outcome.cost_usd, "usage": usage, "report": for_chat(stage_report(stage, outcome.artifacts, store))}


TITLES = {"S1": "Intake", "S2": "URS", "S3": "Requirements", "S3b": "Stack & skills", "S3c": "Logo & brand", "S4": "Architecture", "S5": "Plan", "S2b": "Bug investigation",
          "S7b": "Scoped fix", "build": "Build phase", "deliver": "Delivery phase", "release": "Release phase"}


def stage_report(stage: str, artifacts: dict[str, Any], store, limit: int = 30000) -> str:
    """The stage's output as readable Markdown for the Playground (the same documents the terminal phases write)."""
    from platform_core import overrides
    from platform_core.stages import architecture, intake, plan, requirements, urs

    def read(name):
        return store.read_artifact(name) if has(store, name) else {}

    try:
        if stage == "S1" and "intake" in artifacts:
            text = intake.render_markdown(artifacts["intake"])
        elif stage == "S2" and "urs" in artifacts:
            text = urs.render_markdown(artifacts["urs"], artifacts.get("urs_validation"))
        elif stage == "S3b":
            text = overrides.review_markdown(store, inbox_url())
        elif stage == "S3c" and "brand" in artifacts:
            from platform_core.stages import brand

            text = brand.render_markdown(artifacts["brand"], read("brand_approved") or None)
        elif stage == "S3" and "requirements" in artifacts:
            text = requirements.render_markdown(artifacts["requirements"], read("urs_approved"))
        elif stage == "S4" and "architecture" in artifacts:
            text = architecture.render_markdown(artifacts["architecture"], read("urs_approved").get("title", "Architecture"))
        elif stage == "S5" and "run_plan" in artifacts:
            text = plan.render_markdown(artifacts["run_plan"], artifacts.get("plan_meta") or read("plan_meta"))
        elif stage == "S2b" and "bug_investigation" in artifacts:
            b = artifacts["bug_investigation"]
            text = (f"# Bug investigation\n\n{b['summary']}\n\n**Root cause:** {b['root_cause']}\n\n**Failing test:** `{b['failing_test']}`\n\n"
                    "**Fix plan:**\n" + "\n".join(f"1. {s}" for s in b["fix_plan"]) + f"\n\n**Files:** {', '.join(b['fix_files'])}")
        elif stage == "S7b" and "fix" in artifacts:
            f = artifacts["fix"]
            text = f"# Scoped fix\n\n- branch `{f['branch']}`\n- files: {', '.join(f['files'])}\n- failing test now passes; suite {f['suite']}"
        else:
            text = json.dumps(artifacts, ensure_ascii=False, indent=1, default=str)
    except (KeyError, TypeError, ValueError) as exc:  # a report must never fail the stage
        text = f"(report not available: {exc})"
    return text if len(text) <= limit else text[:limit] + f"\n\n… (shortened; full document in {store.path / 'artifacts'})"


async def post(component, title: str, text: str, usage: dict[str, Any] | None = None) -> None:
    """Show a step or an output in the Playground chat (Langflow posts only input/output nodes unless asked).
    The session is set explicitly: left empty, Langflow converts the run's session name to a UUID, which fails for names
    such as "poc-0001" ("badly formed hexadecimal UUID string")."""
    from lfx.schema.message import Message

    component._stream_to_playground = True
    graph = getattr(component, "graph", None)
    status = getattr(component, "status", None)
    message = Message(text=text, sender="Machine", sender_name=title, session_id=str(getattr(graph, "session_id", "") or ""))
    if usage:  # Langflow shows a message's token usage next to it
        from lfx.schema.properties import Usage

        message.properties.usage = Usage(input_tokens=usage["input"], output_tokens=usage["output"],
                                         total_tokens=usage["input"] + usage["output"])
    try:
        await component.send_message(message)
    except Exception as exc:  # noqa: BLE001 - the chat display must never fail the run
        component.log(f"could not post to the Playground: {exc}") if hasattr(component, "log") else None
    component.status = status  # send_message replaces the node status with the message


# ---- run plan and lineage (shown in the Playground) ----------------------------------------------

PLAN_STAGES = {"delivery": ["S1", "S2", "S3", "S3b", "S3c", "S4", "S5", "build", "deliver", "release"],
               "bugfix": ["S1", "S2b", "S7b", "deliver"]}


def run_plan_table(store, kind: str = "delivery") -> str:
    """Every stage of the flow with its gate and where the run stands."""
    state = store.load_state()
    feedback, paused = state.get("feedback", {}), (state.get("paused_at") or {}).get("stage")
    rows = []
    for stage in PLAN_STAGES[kind]:
        gate = STAGES[stage][0] if stage in STAGES else PHASES[stage][0] or "(gates in the Approval Inbox)"
        rounds = store.gate_rounds(gate) if stage in STAGES else 0
        done = stage_done(store, stage, state)
        if stage in feedback:
            where = f"to rework: {feedback[stage][:60]}"
        elif stage == paused:
            where = "stopped here; review again"
        elif done:
            where = "approved" + (f" (round {rounds})" if rounds > 1 else "")
        elif rounds:
            where = "waiting for review"
        else:
            where = "to do"
        rows.append(f"| {stage} | {TITLES.get(stage, stage)} | {gate} | {where} |")
    return "**Run plan**\n\n| Stage | Step | Gate | Status |\n|---|---|---|---|\n" + "\n".join(rows)


LINEAGE = [  # (stage, approved artifact, built on, field in the artifact naming the parent's fingerprint)
    ("S1", "intake_approved", None, None),
    ("S2", "urs_approved", "intake_approved", None),
    ("S3", "requirements_approved", "urs_approved", "urs_sha256"),
    ("S3b", "stack_and_skills_approved", "requirements_approved", None),
    ("S3c", "brand_approved", "requirements_approved", None),
    ("S4", "architecture_approved", "requirements_approved", "requirements_sha256"),
    ("S5", "run_plan_approved", "architecture_approved", None),
]


def lineage_table(store) -> str:
    """Which approved output came from which stage, what it was built on, and who approved it (round, time)."""
    rows = []
    for stage, art, parent, field in LINEAGE:
        if not has(store, art):
            continue
        gate = STAGES[stage][0]
        decisions = sorted((store.path / "approvals").glob(f"{gate}-decision-r*.json"))
        last = json.loads(decisions[-1].read_text(encoding="utf-8")) if decisions else {}
        data = store.read_artifact(art)
        link = "-"
        if parent and has(store, parent):
            expected = store.artifact_hash(parent)
            claimed = data.get(field) if field else (store.read_artifact("plan_meta").get("architecture_sha256") if stage == "S5" and has(store, "plan_meta") else None)
            link = f"{parent} `{expected[:10]}`" + ("" if claimed is None else (" ✓" if claimed == expected else " ✗ (changed since)"))
        rows.append(f"| {stage} | {art} `{store.artifact_hash(art)[:10]}` | {link} | {gate} r{last.get('round', '?')} {last.get('decision', '')} "
                    f"by {last.get('reviewer', '?')} at {str(last.get('at', ''))[:16]} |")
    if not rows:
        return "**Lineage**: nothing approved yet."
    return ("**Lineage** (✓ = built on the approved version it names)\n\n| Stage | Approved output | Built on | Decision |\n"
            "|---|---|---|---|\n" + "\n".join(rows))


def next_run_id(store) -> str:
    """For Restart: <run-id>-r2, -r3, ... (a fresh run folder)."""
    base = store.run_id.split("-r")[0] if store.run_id.rsplit("-r", 1)[-1].isdigit() else store.run_id
    n = 2
    while (store.path.parent / f"{base}-r{n}").exists():
        n += 1
    return f"{base}-r{n}"


async def start_run(run: dict[str, Any], flow_id: str, session_id: str, client=None) -> str:
    """Start the flow as a Langflow background job (Rerun / Restart / Resume / Start fresh), signed in like the platform
    scripts. The run's settings go to the Run Settings node as tweaks; the need is the chat input."""
    import os

    from platform_core.envfile import load_env
    from platform_core.langflow.client import LangflowClient

    own = client is None
    if own:
        load_env()
        port = os.environ.get("LANGFLOW_PORT", "7860")
        client = LangflowClient(os.environ.get("LANGFLOW_URL") or f"http://127.0.0.1:{port}")
    try:
        settings = {k: run[k] for k in ("run_id", "work_type", "repo", "build_budget", "runs_dir") if k in run}
        return await client.start(str(flow_id), run["need"], session_id=session_id, tweaks={"settings": settings})
    finally:
        if own:
            await client.aclose()


async def run_phase(phase: str, run: dict[str, Any], llm=None, on_gate=None) -> dict[str, Any]:
    """Run a whole phase with the run's Stack & skills edits active. on_gate(title, text), when given, is awaited with a chat
    message each time one of the phase's gates opens or is decided (ChatGates)."""
    from platform_core.skills import reset_overlay, use_overlay

    store = store_for(run)
    token = use_overlay(store.path / "overrides")
    mark_running(store, phase)
    error: BaseException | None = None
    try:
        return await _run_phase(phase, run, llm, on_gate)
    except BaseException as exc:
        error = exc
        raise
    finally:
        mark_finished(store, phase, error)
        reset_overlay(token)


async def _run_phase(phase: str, run: dict[str, Any], llm=None, on_gate=None) -> dict[str, Any]:
    """Run a whole phase (its own gates go to the Approval Inbox) and commit project memory."""
    from platform_core.inbox import InboxGates
    from platform_core.memory import MemoryKeeper
    from platform_core.phases import deliver_with_send_back, run_build_phase, workspace_for, wrap_reviewer
    from platform_core.settings import Orchestration, SubagentPolicy
    from platform_core.stages import release

    store = store_for(run)
    settings = store.load_state().get("run_settings") or {}
    repo = target_repo(run, settings)  # a run started without a Repository gets a new folder for new development (default_repo)
    if repo != run.get("repo"):
        run = {**run, "repo": repo}
        store.update_state(run_settings={**settings, "repo": repo})
    llm = llm or caller()
    from platform_core.scheduler import ASK_ON_FAILURE

    ASK_ON_FAILURE.set(True)  # a failed task waits at E2 (Retry / Stop) instead of ending the phase
    inbox = InboxGates(store)
    if on_gate:  # "waiting" from inside the chain (narrowed options), the choice from outside the role check
        waiting = ChatGates(inbox, store.run_id, on_gate)
        reviewer = ChatGates(wrap_reviewer(waiting, store), store.run_id, on_gate, announce="decided", source=waiting)
    else:
        reviewer = wrap_reviewer(inbox, store)
    orch = Orchestration.load()
    ws = workspace_for(store, run["repo"])
    if phase == "build":
        publish_docs(store, ws, "design approved")
        from platform_core.layout import run_layout
        from platform_core.stages.brand import publish_brand

        publish_brand(store, ws, run_layout(store).get("brand_dir") or "brand/")  # the chosen logo and brand, before the UI is built
        result = await run_build_phase(store, ws, llm, reviewer, scheduler_kwargs=orch.scheduler_kwargs("build"),
                                       subagents=SubagentPolicy.load())
    elif phase == "deliver":
        result = await deliver_with_send_back(store, ws, llm, reviewer, orch=orch, subagents=SubagentPolicy.load(),
                                              on_phase=lambda p: mark_running(store, p))
    else:
        rel = release.Release(llm, store, ws, reviewer)
        result = await release.run_release_phase(rel, reviewer, store, budget_usd=orch.budget("release", 3.0))
    MemoryKeeper(store).flush(ws)
    if phase == "deliver" and result.status == "completed":
        publish_docs(store, ws, "delivery approved")
    if result.status == "stopped":
        return {"run": run, "stage": phase, "gate": "", "stopped": True, "artifacts": {},
                "summary": f"{TITLES.get(phase, phase)} stopped ({result.reason}; ${result.spent_usd:.2f} spent). Finished tasks and "
                           f"approvals are kept: Resume continues from here (run page, or run the flow again with Run ID "
                           f"{run['run_id']})."}
    if result.status != "completed":
        raise RuntimeError(f"{phase} phase {result.status}: {result.reason}")
    store.update_state(**{PHASES[phase][2]: True})
    gate = PHASES[phase][0]
    return {"run": run, "stage": phase, "gate": gate, "round": (store.gate_rounds(gate) + 1) if gate else 1,
            "summary": f"{phase} phase completed (${result.spent_usd:.2f}); topic {ws.topic} in {run['repo']}", "artifacts": {}}


# ---- where the application's outputs are, and its documents in the app repository -----------------


def app_repo(store) -> str:
    """The run's target repository (Run Settings, or default_repo() for new development), as far as it is known."""
    state = store.load_state()
    settings = state.get("run_settings") or {}
    try:
        return target_repo({"run_id": store.run_id, "runs_dir": str(store.path.parent), **settings}, settings)
    except ValueError:
        return ""


CODE_LABELS = {"backend": "Backend code", "frontend": "Frontend", "middleware": "Middleware", "integration": "Integrations"}
PACKAGING_FILES = ("dockerfile", "compose", "requirements", "env_example", "release_notes")  # shown in this order
MAX_LISTED = 8  # folders listed per row of the output map before "and N more"


def _readable(pattern: str) -> str:
    """A layout pattern with its placeholders as <name> ("modules/{module}/src/" -> "modules/<module>/src/")."""
    import re

    return re.sub(r"\{(\w+)\}", r"<\1>", pattern)


def _kind_root(pattern: str) -> str:
    """The folder a code pattern stands for: its fixed start when only sub-folders vary ("backend/app/{path}" ->
    "backend/app/"), else the pattern with readable placeholders ("modules/<module>/src/<package>/")."""
    head = pattern.split("{", 1)[0]
    return head if pattern[len(head):] in ("", "{path}") else _readable(pattern)


def _run_architecture(store) -> dict[str, Any] | None:
    """The approved architecture, else the one waiting at G-ARCH, else None (its components fill in the output map)."""
    for name in ("architecture_approved", "architecture"):
        if has(store, name):
            try:
                return store.read_artifact(name)
            except Exception:  # noqa: BLE001 - the output map must never fail a node
                return None
    return None


def layout_folders(layout: dict[str, Any], arch: dict[str, Any] | None) -> dict[str, list[str]]:
    """Folders of the application per row of the output map, from the run's repository layout: the code folder of each kind
    of component (each component's own folder when the layout has one per module and the architecture names them), and the
    test folders (the layout's test paths, plus the components' own when they are elsewhere). Paths are repository-relative."""
    from governance.layout import component_paths, expand, norm_dir

    comps = [c for c in (arch or {}).get("components", []) if c.get("kind") and c.get("module_path")]
    roots = [norm_dir(t) for t in (layout.get("python") or {}).get("testpaths") or []]
    out: dict[str, list[str]] = {}
    own_tests: list[str] = []
    for kind, variants in (layout.get("components") or {}).items():
        if not variants:
            continue
        mine = [component_paths(layout, c) for c in comps if c["kind"] == kind]
        code = [_kind_root(v["code"]) for v in variants]
        if comps and any("<" in c for c in code):  # one folder per module: the architecture's components say which (or none)
            code = [p["code"] for p in mine]
        tests = ([p["tests"] for p in mine] if comps else
                 [_readable(expand(v["tests"], {"code": _kind_root(v["code"])}) or "") for v in variants if v.get("tests")])
        own_tests += [t for t in tests if t and not any(t.startswith(r) for r in roots)]
        if kind in CODE_LABELS:
            out[kind] = list(dict.fromkeys(code))
    out["tests"] = list(dict.fromkeys(own_tests + roots))
    return out


def _listed(R: Path, folders: list[str]) -> str:
    shown = ", ".join(f"`{R / f}`" for f in folders[:MAX_LISTED])
    return shown + (f" and {len(folders) - MAX_LISTED} more" if len(folders) > MAX_LISTED else "")


def output_map(store) -> str:
    """Where this run's application outputs are: code, packaging, infrastructure, memory, documents, artifacts, records. The
    folders come from the run's repository layout (platform_core.layout.run_layout); python-web-v1 gives backend/app/,
    frontend/, tests/, the packaging files at the root, infra/ and docs/."""
    from governance.layout import DEFAULT, load_profile, packaging
    from platform_core.layout import run_layout

    state = store.load_state()
    repo = app_repo(store)
    topic = state.get("topic_branch") or (state.get("run_settings") or {}).get("topic") or "decided at G-INTAKE"
    layout = run_layout(store)
    R = Path(repo) if repo else None
    rows = [("Application repository", f"`{repo}` on branch `{topic}` (merged into `development` at G-MERGE)" if repo
             else "set Repository in Run Settings (an existing product's folder)")]
    if {k: v for k, v in layout.items() if k != "source"} != load_profile(DEFAULT):  # the default layout is not repeated
        from platform_core.overrides import layout_view

        view = layout_view(store)
        rows.append(("Repository layout", f"{view['name']} ({view['source']})"))
    if R is not None:
        folders = layout_folders(layout, _run_architecture(store))
        for key, label in (*CODE_LABELS.items(), ("tests", "Tests")):
            if folders.get(key):
                rows.append((label, _listed(R, folders[key])))
        pack = packaging(layout)
        release = layout.get("release") or {}
        docs_root = (layout.get("docs") or {}).get("root")
        rows.append(("Packaging (Deliver)", f"`{R}` : " + ", ".join(pack[k] for k in PACKAGING_FILES if pack.get(k))))
        if release.get("infra_dir"):
            cicd = (f"`{R / '.github' / 'workflows'}` on `cicd/…`" if release.get("workflows")
                    else "CI/CD workflows are not changed (the repository's `.github/` is its own)")
            rows.append(("Infrastructure / CI/CD (Release)", f"`{R / release['infra_dir']}` on branch `infra/…`; {cicd}"))
        from platform_core.memory import memory_enabled

        rows += [("Project memory", f"`{R / '.agentic' / 'memory'}`" if memory_enabled(layout) else
                  "not committed: this layout keeps project memory and the run's records in the run folder (Run records below)"),
                 ("Documents in the app", f"`{R / docs_root}` (approved copies, committed on `{topic}`)" if docs_root else
                  "not published: this layout keeps the run's documents in the run folder (Documents (run) below)")]
    local = store.path / "artifacts" / "local_env.json"
    if local.exists():
        url = json.loads(local.read_text(encoding="utf-8")).get("url")
        if url:
            rows.append(("Running app (local)", str(url)))
    rows += [("Documents (run)", f"`{store.path / 'docs'}`"), ("Approved artifacts", f"`{store.path / 'artifacts'}`"),
             ("Run records, tokens and cost", f"`{store.path}`, `{store.path.parent / 'ledger.jsonl'}`")]
    return "**Where the outputs are**\n\n| Output | Location |\n|---|---|\n" + "\n".join(f"| {a} | {b} |" for a, b in rows)


DOCS_COMMIT = "docs: approved documents of run"


def publish_docs(store, ws, when: str) -> list[str]:
    """Commit the run's approved documents into the app repository's documents folder on the topic branch, so they go into
    the pull request with the code. The folders come from the run's repository layout (docs.root, docs.fallback; python-web-v1:
    docs/ and docs/agentic/); a layout without docs.root (modular-monorepo) keeps them in the run folder and nothing is
    published. A checkout with uncommitted changes is left alone; the prerequisites report (about this machine, not the
    application) is not copied. A document the repository already has and the platform did not write (e.g. a hand-written
    docs/architecture/overview.md) is never overwritten: the run's version goes to the fallback folder instead (or is not
    copied when the layout has none)."""
    from governance.layout import inside, norm_dir
    from platform_core.layout import run_layout

    docs = run_layout(store).get("docs") or {}
    root = Path(norm_dir(docs["root"])) if docs.get("root") else None
    fallback = Path(norm_dir(docs["fallback"])) if docs.get("fallback") else None
    src = store.path / "docs"
    if root is None or not src.exists() or ws.topic not in ws.branches():
        return []
    current = ws.git("branch", "--show-current", check=False)
    if current != ws.topic:
        if ws.git("status", "--porcelain", check=False):
            return []
        ws.git("checkout", "-q", ws.topic)
    copied, folders = [], [root.as_posix()]
    try:
        for f in sorted(src.rglob("*.md")):
            if f.name == "prerequisites.md":
                continue
            rel = root / f.relative_to(src)
            if (ws.repo / rel).exists() and not ws.git("log", "-1", "--format=%s", "--", rel.as_posix(), check=False).startswith(DOCS_COMMIT):
                if fallback is None:
                    continue  # the project's own document stays as it is, and this layout has no other folder for the run's
                rel = fallback / f.relative_to(src)  # the project's own document stays as it is
                if not inside(fallback.as_posix(), root.as_posix()) and fallback.as_posix() not in folders:
                    folders.append(fallback.as_posix())
            target = ws.repo / rel
            text = f.read_text(encoding="utf-8")
            if not target.exists() or target.read_text(encoding="utf-8") != text:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
                copied.append(rel.as_posix())
        if copied:
            ws.git("add", *(d for d in folders if (ws.repo / d).exists()))
            ws.git("commit", "-q", "-m", f"{DOCS_COMMIT} {store.run_id} ({when})")
    finally:
        if current and current != ws.topic:
            ws.git("checkout", "-q", current, check=False)
    return copied


def stage_document(stage: str, store) -> str:
    """A stage's or phase's full document for its Document node on the canvas, with the output map."""
    names = STAGE_ARTIFACTS.get(stage, ())
    if names and has(store, names[0]):
        body = stage_report(stage, {n: store.read_artifact(n) for n in names if has(store, n)}, store, limit=200_000)
    elif stage in PHASES:
        card = run_card(store.path.parent, store.run_id)
        st = next((s for s in card["stages"] if s["stage"] == stage), {})
        body = (f"# {TITLES.get(stage, stage)}\n\nStatus: {st.get('status', '-')}" + (f" ({st['detail']})" if st.get("detail") else "")
                + "\n\nIts own stage gates are answered in the Approval Inbox or the run page's Approvals tab.")
    else:
        body = f"# {TITLES.get(stage, stage)}\n\nNo output yet."
    return f"{body}\n\n{output_map(store)}"


OUTCOMES = ("request_changes", "rerun", "restart", "stop", "reject")
DEFAULT_COMMENTS = {"request_changes": "Changes requested in Langflow", "rerun": "Rerun requested in the Playground",
                    "restart": "Restart requested in the Playground", "stop": "Stopped in the Playground", "reject": "Rejected"}


def record_outcome(pack: dict[str, Any], outcome: str, graph) -> tuple[str, dict[str, Any] | None]:
    """What a gate's non-approve branch does. Returns (message, run to start now or None).

    request_changes  keep the comment as feedback; the stage is reworked the next time the flow runs with this Run ID
    rerun            the same, and the flow starts again now (approved stages pass, this stage is reworked)
    restart          a fresh run (<run-id>-r2) with the same settings starts now, from S1
    stop             nothing more runs; the next run with this Run ID shows this stage's review again, without redoing it
    reject           the run is rejected
    """
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome {outcome!r}")
    run, store = pack["run"], store_for(pack["run"])
    gate, stage, round_ = pack["gate"], pack["stage"], pack.get("round", 1)
    node = STAGES[stage][1] if stage in STAGES else PHASES[stage][1]
    raw = injected_decision(graph, node)
    comment = str(raw.get("comment") or "").strip() or DEFAULT_COMMENTS[outcome]
    if pack.get("failed") and outcome in ("rerun", "request_changes"):  # retry after a failure: say what went wrong
        error = ""
        req = store.path / "approvals" / f"{gate}-request-r{round_}.json"
        if req.exists():
            error = (json.loads(req.read_text(encoding="utf-8")).get("data") or {}).get("error", "")
        typed = str(raw.get("comment") or "").strip()
        comment = (f"{typed}\n\n" if typed else "") + f"The previous attempt failed: {error or 'see the run log'}"
    reviewer = str(raw.get("reviewer") or "langflow")
    if outcome == "stop":  # no decision on the output: it is reviewed again later at the same round
        store.update_state(status="stopped", paused_at={"stage": stage, "gate": gate, "round": round_})
        store.append_event({"event": "gate_deferred", "gate": gate, "stage": stage, "round": round_, "reviewer": reviewer, "via": "langflow"})
        return ((f"{gate}: stopped by {reviewer}. Nothing more runs. Run the flow again with Run ID {run['run_id']} to review "
                f"{stage} again (it is not redone)."), None)
    path = store.path / "approvals" / f"{gate}-decision-r{round_}.json"
    if not path.exists():
        store.write_gate_decision(gate, round_, {"decision": "request_changes" if outcome in ("rerun", "request_changes") else outcome,
                                                 "reviewer": reviewer, "comment": comment, "artifacts": pack.get("artifacts", {}),
                                                 "via": "langflow", "action": outcome})
    if outcome in ("request_changes", "rerun"):
        feedback = {**store.load_state().get("feedback", {}), stage: comment}
        store.update_state(feedback=feedback, status="changes_requested")
        if outcome == "rerun":
            return (f"{gate}: rerunning {stage} now ({comment}). Approved stages pass automatically.", run)
        return ((f"{gate}: changes requested for {stage} ({comment}). Run the flow again with Run ID {run['run_id']}: approved "
                f"stages pass automatically and {stage} is reworked with this comment."), None)
    if outcome == "restart":
        from platform_core.run_control import prepare_fresh

        fresh = {**run, **prepare_fresh(store, reviewer)}
        store.update_state(status="restarted", reason=f"restarted at {gate} as {fresh['run_id']}")
        return f"{gate}: restarting from S1 as run {fresh['run_id']} (same need and settings).", fresh
    store.update_state(status="rejected", reason=f"{gate} rejected: {comment}")
    return f"{gate}: run {run['run_id']} rejected ({comment}).", None


def resume_paused(store, stage: str) -> dict[str, Any] | None:
    """After Stop: the pack that shows this stage's earlier review again (same round), or None."""
    paused = store.load_state().get("paused_at") or {}
    if paused.get("stage") != stage:
        return None
    req_path = store.path / "approvals" / f"{paused['gate']}-request-r{paused['round']}.json"
    if not req_path.exists():
        return None
    req = json.loads(req_path.read_text(encoding="utf-8"))
    store.update_state(paused_at=None, status="executing")
    return {"stage": stage, "gate": paused["gate"], "round": paused["round"], "summary": req.get("summary", "") + "\n(review again after Stop)",
            "artifacts": req.get("artifacts", {}), "artifact_dir": str(store.path / "artifacts")}


def runs_overview(runs_root: str | Path, limit: int = 20) -> list[dict[str, Any]]:
    """Progress, stage status and tokens / cost per stage for the most recent runs (the Approval Inbox side bar)."""
    root = Path(runs_root)
    dirs = sorted((d for d in root.iterdir() if (d / "state.json").exists()), key=lambda d: (d / "state.json").stat().st_mtime,
                  reverse=True)[:limit] if root.exists() else []
    return [run_card(root, d.name) for d in dirs]


def run_card(runs_root: str | Path, run_id: str) -> dict[str, Any]:
    """One run: status, progress, each stage's status, and tokens / cost per stage."""
    from platform_core.runstore import RunStore

    root = Path(runs_root)
    store = RunStore(root, run_id)
    state = store.load_state()
    kind = "bugfix" if state.get("work_type") in ("bug_fix", "hot_fix") else "delivery"
    running, failed = state.get("running") or {}, state.get("failed_at") or {}
    stop = (state.get("control") or {}).get("stop")
    inbox = inbox_waiting(root, run_id)
    events = store.events()
    stages = []
    for stage in PLAN_STAGES[kind]:
        done = stage_done(store, stage, state)
        waiting = stage in STAGES and not done and store.gate_rounds(STAGES[stage][0]) > 0
        status, detail, activity = ("done" if done else "waiting" if waiting else "todo"), "", []
        if stage in PHASE_SUB_RUN and not done:
            finished, total = phase_progress(events, f"{run_id}-{PHASE_SUB_RUN[stage]}")
            if running.get("stage") == stage and not stop:
                plan = store.read_artifact("run_plan_approved") if stage == "build" and has(store, "run_plan_approved") else {}
                activity = phase_activity(events, f"{run_id}-{PHASE_SUB_RUN[stage]}",
                                          {t["id"]: t.get("agent_id", "") for t in plan.get("tasks", [])})
            gates = [g for g in inbox if phase_of_gate(g) == stage]
            if total:
                detail = f"{finished} of {total} tasks"
            if gates:
                status, detail = "waiting", ", ".join(filter(None, [detail, "waiting at " + ", ".join(g["gate"] for g in gates)]))
            elif total and status == "todo":
                status = "stopped"  # started earlier, not running now
        if not done and running.get("stage") == stage:
            status = "waiting" if status == "waiting" else "running"
            detail = ", ".join(filter(None, [detail, f"since {str(running.get('since', ''))[11:16]} UTC"]))
        elif not done and failed.get("stage") == stage:
            status, detail = "failed", str(failed.get("error", ""))[:160]
        if stop and status == "running":
            status = "stopped"
        stages.append({"stage": stage, "title": TITLES.get(stage, stage), "status": status, "detail": detail, "activity": activity})
    records = read_ledger(root, run_id)
    stage_of = dict(AGENT_STAGE)
    if kind == "bugfix":
        stage_of.update({"a05-backend": "S7b", "a07-ui": "S7b"})
    per_stage = []
    for stage in [*PLAN_STAGES[kind], "other"]:
        mine = [r for r in records if stage_of.get(r.get("agent_id"), "other") == stage]
        if mine:
            per_stage.append({"stage": stage, "title": TITLES.get(stage, stage), **usage_of(mine)})
    now = next((s for s in stages if s["status"] in ("running", "waiting", "failed", "stopped")), None)
    if all(s["status"] == "done" for s in stages):
        status = "done"
    elif stop:
        status = f"stopped by {stop.get('by', 'a reviewer')}"
    elif now and now["status"] == "running":
        status = f"running {now['title']}"
    elif now and now["status"] == "waiting":
        gate = STAGES[now["stage"]][0] if now["stage"] in STAGES else now["detail"].split("waiting at ")[-1]
        status = f"waiting at {gate}"
    elif now and now["status"] == "failed":
        status = f"failed at {now['title']}"
    elif now and now["status"] == "stopped":
        status = f"stopped at {now['title']}"
    else:
        status = "in progress" if any(s["status"] == "done" for s in stages) else (state.get("status") or "created")
    return {"run_id": run_id, "work_type": state.get("work_type"), "kind": kind, "status": status, "need": state.get("need", "")[:160],
            "done": sum(1 for s in stages if s["status"] == "done"), "total": len(stages), "stages": stages,
            "usage": per_stage, "total_usage": usage_of(records),
            "last_activity": str(records[-1].get("ts", ""))[:19] if records else ""}


PHASE_GATES = {"build": ("S6", "S7", "S7c", "S8", "S9", "S10"), "deliver": ("S11", "S12", "S13", "S14", "S14a", "S14b", "S14c", "S15"),
               "release": ("S16", "S17", "S18", "S19")}


def phase_of_gate(item: dict[str, Any]) -> str:
    """Which phase an Approval Inbox request belongs to (E-gates: the phase whose sub-run asked)."""
    stage = item.get("stage") or ""
    for phase, stages in PHASE_GATES.items():
        if stage in stages:
            return phase
    return {"build": "build", "delivery": "deliver", "release": "release"}.get(str(item.get("sub_run", "")), "build")


def inbox_waiting(runs_root: Path, run_id: str) -> list[dict[str, Any]]:
    from platform_core.inbox.gates import pending

    try:
        return [p for p in pending(runs_root) if p.get("run_id") == run_id]
    except OSError:
        return []


def phase_activity(events: list[dict[str, Any]], sub_run: str, agents: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """The tasks of a phase that are running now, each with its agent, attempt, start time and skill sub-agents
    ({skill, state: running | done | failed}), from the scheduler's events. `agents`: task id -> agent, for events from
    before the agent was recorded."""
    running: dict[str, dict[str, Any]] = {}
    for e in events:
        if e.get("run_id") != sub_run:
            continue
        kind, task = e.get("event"), e.get("task")
        if kind in ("run_started", "run_resumed", "run_finished"):
            running.clear()  # a new start: what ran before is gone
        elif kind == "task_started":
            running[task] = {"task": task, "stage": e.get("stage"), "agent": e.get("agent") or (agents or {}).get(task, ""),
                             "attempt": e.get("attempt", 1), "since": e.get("at", ""), "skills": []}
        elif kind in ("task_done", "task_failed"):
            running.pop(task, None)
        elif kind in ("skill_started", "skill_done", "skill_failed") and task in running:
            skills = running[task]["skills"]
            if kind == "skill_started":
                skills.append({"skill": e.get("skill"), "agent": e.get("agent"), "state": "running", "since": e.get("at", "")})
            else:
                for s in reversed(skills):
                    if s["skill"] == e.get("skill") and s["state"] == "running":
                        s["state"] = "done" if kind == "skill_done" else "failed"
                        break
    return list(running.values())


def activity_markdown(activity: list[dict[str, Any]]) -> str:
    if not activity:
        return ""
    marks = {"running": "⏳", "done": "✓", "failed": "✗"}
    rows = [f"| {a['task']} | {a['stage']} | {a['agent']} | {a['attempt']} | {str(a['since'])[11:19]} UTC | "
            + (", ".join(f"{marks.get(s['state'], '')} {s['skill']}" for s in a["skills"]) or "(skills are shown once Langflow runs "
               "the current platform code)") + " |" for a in activity]
    return ("## Running now\n\n| Task | Stage | Agent | Attempt | Since | Skill sub-agents |\n|---|---|---|---|---|---|\n"
            + "\n".join(rows))


def phase_progress(events: list[dict[str, Any]], sub_run: str) -> tuple[int, int]:
    """(finished tasks, all tasks) of a phase from its scheduler events."""
    total, finished = 0, set()
    for e in events:
        if e.get("run_id") != sub_run:
            continue
        if e.get("event") in ("run_started", "run_resumed"):
            total = int(e.get("tasks") or total)
        elif e.get("event") == "task_done":
            finished.add(e.get("task"))
    return len(finished), total


STAGE_ARTIFACTS = {"S1": ("intake",), "S2": ("urs", "urs_validation"), "S3": ("requirements",), "S3b": ("stack_and_skills",),
                   "S3c": ("brand",),
                   "S4": ("architecture",), "S5": ("run_plan", "plan_meta"), "S2b": ("bug_investigation",), "S7b": ("fix",)}
FLOW_FOR_KIND = {"delivery": "agentic-delivery-pipeline", "bugfix": "agentic-bug-fix"}
FLOW_IDS_FILE = "langflow-flows.json"  # in the runs folder; written by platform_core.langflow.setup


def langflow_url(runs_root: str | Path, run_settings: dict[str, Any], kind: str) -> str:
    """The Langflow editor of the flow that runs this run (the Langflow home page when the flow id is not known)."""
    import os

    base = os.environ.get("LANGFLOW_URL", "http://127.0.0.1:7860").rstrip("/")
    flow_id = run_settings.get("flow_id")
    if not flow_id:
        ids_file = Path(runs_root) / FLOW_IDS_FILE
        if ids_file.exists():
            flow_id = json.loads(ids_file.read_text(encoding="utf-8")).get(FLOW_FOR_KIND[kind])
    return f"{base}/flow/{flow_id}" if flow_id else base


def run_outputs(runs_root: str | Path, run_id: str) -> dict[str, Any]:
    """Every output of a run, as full Markdown (diagrams kept): the overview, the prerequisites report and each stage's document
    (the Approval Inbox outputs page)."""
    from platform_core.runstore import RunStore

    root = Path(runs_root)
    store = RunStore(root, run_id)
    card = run_card(root, run_id)
    kind = card["kind"]
    usage = {u["stage"]: u for u in card["usage"]}
    overview = "\n\n".join([f"# Run {run_id}", card["need"], overall_progress(store, kind), run_plan_table(store, kind),
                             output_map(store), lineage_table(store), usage_table(store, kind)])
    prereq = store.path / "docs" / "prerequisites.md"
    sections = [{"id": "overview", "title": "Overview", "status": card["status"], "markdown": overview},
                {"id": "P", "title": "P Prerequisites", "status": "done" if prereq.exists() else "todo",
                 "markdown": prereq.read_text(encoding="utf-8") if prereq.exists() else "Not run yet."}]
    for st in card["stages"]:
        stage = st["stage"]
        names = STAGE_ARTIFACTS.get(stage, ())
        if names and has(store, names[0]):
            text = stage_report(stage, {n: store.read_artifact(n) for n in names if has(store, n)}, store, limit=500_000)
        elif stage in PHASES:
            text = (f"# {TITLES[stage]}\n\nRuns as one node on the canvas; its own stage gates wait in the Approval Inbox, and its "
                    "documents go to the target repository.")
            if st.get("activity"):
                text += "\n\n" + activity_markdown(st["activity"])
        else:
            text = "No output yet."
        gate = STAGES[stage][0] if stage in STAGES else PHASES[stage][0] if stage in PHASES else ""
        sections.append({"id": stage, "title": f"{stage} {st['title']}" if stage in STAGES else st["title"], "gate": gate,
                         "status": st["status"], "detail": st.get("detail", ""), "activity": st.get("activity", []), "markdown": text,
                         "usage": usage.get(stage)})
    state = store.load_state()
    return {**{k: card[k] for k in ("run_id", "work_type", "status", "need", "done", "total", "total_usage")},
            "langflow_url": langflow_url(root, state.get("run_settings") or {}, kind), "sections": sections}


def skip_reason(store, stage: str, run: dict[str, Any]) -> str | None:
    """A design stage this run does not need (S3c with Logo and brand = None): recorded as passed, so its gate does not wait."""
    if stage != "S3c":
        return None
    from platform_core.stages.brand import mode_of

    if mode_of(brand_settings(store, run)) != "none":
        return None
    if not has(store, "brand_approved"):
        store.write_artifact("brand", {"mode": "none"})
        store.write_artifact("brand_approved", {"mode": "none", "approved_by": "run settings"})
    return "Logo and brand is not part of this run (Run Settings: Logo and brand = None)"


def brand_settings(store, run: dict[str, Any]) -> dict[str, Any]:
    """The run settings S3c works with. Logo and brand is fixed for a run (Run Settings keeps the first choice); a run whose S3c
    already made concepts or checked files (a 'brand' artifact with mode auto or manual) keeps that mode, so a flow sent with
    Logo and brand = None never drops them or writes a 'none' approval over them."""
    settings = {**(store.load_state().get("run_settings") or {}), **run}
    try:
        made = str((store.read_artifact("brand") or {}).get("mode") or "") if has(store, "brand") else ""
    except (FileNotFoundError, ValueError):
        made = ""
    if made in ("auto", "manual"):
        settings["brand_mode"] = made
    return settings


class FailedStageApproval(ValueError):
    """Approve was chosen at the gate of a stage that failed: there is nothing to approve."""


def failed_stage_pack(stage: str, run: dict[str, Any], error: BaseException) -> dict[str, Any]:
    """A design stage failed (its checks still objected after the retries, an agent call failed, ...): instead of ending the
    flow, its gate opens with the error so the person can retry (Rerun, or Request Changes with guidance), stop or restart."""
    store = store_for(run)
    gate = STAGES[stage][0]
    round_ = store.gate_rounds(gate) + 1
    text = str(error).strip() or type(error).__name__
    outputs = getattr(error, "last_outputs", None) or {}
    hashes = {name: store.write_artifact(name, data) for name, data in outputs.items()}  # the last attempt, to fix
    fixable = bool(hashes)
    page = f"{inbox_url()}/outputs?run={store.run_id}#{stage}"
    summary = (f"{stage} {TITLES.get(stage, '')} FAILED: {text[:2500]}\n\nRerun: the agents start again with this error as "
               "guidance (Request Changes: with what to do differently)."
               + (f" Fix and retry: on the run page ({page}) fix the last attempt with Fix with agent or by editing it, then "
                  "Approve here." if fixable else "")
               + " Stop pauses here; Restart starts a fresh run. Approve works only after a fix passed the checks.")
    store.write_gate_request(gate, round_, {"stage": stage, "summary": summary, "artifacts": hashes, "allowed": ["request_changes", "reject"],
                                            "data": {"failed": True, "fixable": fixable, "error": text[:4000]}, "via": "langflow"})
    store.append_event({"event": "stage_failed", "stage": stage, "gate": gate, "round": round_, "error": text[:1000]})
    return {"run": run, "stage": stage, "gate": gate, "round": round_, "summary": summary, "artifacts": hashes, "failed": True,
            "fixable": fixable, "error": text[:4000]}


def fixed_waiting_pack(store, stage: str, run: dict[str, Any]) -> dict[str, Any] | None:
    """When the flow runs again after a failed stage was fixed on the run page: show that fixed output at the gate again
    (not redone), so Approve continues with it."""
    if stage not in STAGES or has(store, STAGES[stage][2]):
        return None
    gate = STAGES[stage][0]
    round_ = store.gate_rounds(gate)
    req_path = store.path / "approvals" / f"{gate}-request-r{round_}.json"
    if not round_ or not req_path.exists() or (store.path / "approvals" / f"{gate}-decision-r{round_}.json").exists():
        return None
    req = json.loads(req_path.read_text(encoding="utf-8"))
    if not (req.get("data") or {}).get("fixed"):
        return None
    return {"run": run, "stage": stage, "gate": gate, "round": round_, "summary": req.get("summary", ""),
            "artifacts": req.get("artifacts", {}), "failed": True, "fixed": True}


def stage_fixed(pack: dict[str, Any]) -> bool:
    """A failed stage whose last attempt was fixed on the run page (fixer agent or by hand) and passed the checks."""
    store = store_for(pack["run"])
    gate = STAGES[pack["stage"]][0] if pack["stage"] in STAGES else ""
    req = store.path / "approvals" / f"{gate}-request-r{pack.get('round', 1)}.json"
    return req.exists() and bool((json.loads(req.read_text(encoding="utf-8")).get("data") or {}).get("fixed"))
