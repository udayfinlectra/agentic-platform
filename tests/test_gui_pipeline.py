"""The GUI pipeline nodes (Langflow canvas) driven offline: stage -> gate decision -> next stage, rework, auto-pass."""

import json
from types import SimpleNamespace

import pytest

from platform_core import gui_pipeline as N
from platform_core.langflow.flows import BUGFIX_FLOW, PIPELINE_FLOW, pipeline_flow
from platform_core.runstore import RunStore
from platform_core.stages.callers import GatewayCaller
from tests import test_design_phase as D
from tests import test_intake_delta as I
from tests import test_requirements_stage as R
from tests import test_urs_stage as U


def llm():
    base = D.full_script()

    def script(call):
        if "# Skill: work-classification" in call.system:
            return I.classification(work_type="new_development", name="initial setup", affected_modules=[], risks=[])
        return base(call)
    return GatewayCaller(R.gateway_with(script))


def run_settings(tmp_path, run_id="run-gui"):
    return {"run_id": run_id, "need": U.NEED, "work_type": "new_development", "repo": "", "build_budget": 10.0,
            "runs_dir": str(tmp_path / "runs"), "topic": "feature/initial-setup"}


def graph(decisions=None, run_id="lf-1"):
    return SimpleNamespace(run_id=run_id, human_input_decisions=decisions or {})


async def test_design_stages_through_their_gates(tmp_path):
    caller, run = llm(), run_settings(tmp_path)
    pack = {"run": run}
    answers = {"OQ-001": "Yes", "OQ-002": "7 years"}
    for stage, gate_node in (("S1", "gate_s1"), ("S2", "gate_s2"), ("S3", "gate_s3"), ("S4", "gate_s4"), ("S5", "gate_s5")):
        decision = {"action_id": "approve", "reviewer": "po", "answers": answers} if pack.get("stage") == "S2" else {"action_id": "approve"}
        prev_node = N.STAGES[pack["stage"]][1] if pack.get("stage") else "none"
        N.record_previous(pack, graph({f"{prev_node}:lf-1": decision}), caller)
        pack = await N.run_stage(stage, run, caller)
        assert pack["gate"] == N.STAGES[stage][0] and pack["round"] == 1
    N.record_previous(pack, graph({"gate_s5:lf-1": {"action_id": "approve", "reviewer": "tl"}}), caller)
    store = RunStore(tmp_path / "runs", "run-gui")
    for artifact in ("intake_approved", "urs_approved", "requirements_approved", "architecture_approved", "run_plan_approved"):
        assert N.has(store, artifact), artifact
    assert store.read_artifact("urs_approved")["resolved_questions"]  # answers given in the resume decision were applied
    decisions = sorted(p.name for p in (store.path / "approvals").glob("*-decision-*.json"))
    assert decisions == ["G-ARCH-decision-r1.json", "G-INTAKE-decision-r1.json", "G-PLAN-decision-r1.json",
                         "G-REQ-decision-r1.json", "G-URS-decision-r1.json"]
    assert json.loads((store.path / "approvals" / "G-PLAN-decision-r1.json").read_text(encoding="utf-8"))["via"] == "langflow"


async def test_request_changes_then_rerun_reworks_only_that_stage(tmp_path):
    caller, run = llm(), run_settings(tmp_path, "run-rework")
    s1 = await N.run_stage("S1", run, caller)
    message, start = N.record_outcome(s1, "request_changes", graph({"gate_s1:lf-1": {"action_id": "request_changes", "comment": "call it leave-app"}}))
    store = RunStore(tmp_path / "runs", "run-rework")
    assert start is None and "Run the flow again with Run ID run-rework" in message
    assert store.load_state()["feedback"] == {"S1": "call it leave-app"}
    again = await N.run_stage("S1", run, caller)
    assert again["round"] == 2 and "reworked with your comment: call it leave-app" in again["summary"]
    assert store.load_state()["feedback"] == {}
    rejected, start = N.record_outcome(again, "reject", graph({"gate_s1:lf-1": {"action_id": "reject", "comment": "out of scope"}}))
    assert start is None and "rejected (out of scope)" in rejected and store.load_state()["status"] == "rejected"


async def test_rerun_restart_and_stop(tmp_path):
    caller, run = llm(), run_settings(tmp_path, "run-ctl")
    store = N.store_for(run)
    store.update_state(run_settings=run)
    s1 = await N.run_stage("S1", run, caller)
    message, start = N.record_outcome(s1, "rerun", graph())
    assert start["run_id"] == "run-ctl" and "rerunning S1 now" in message
    assert store.load_state()["feedback"] == {"S1": "Rerun requested in the Playground"}
    again = await N.run_stage("S1", run, caller)
    message, start = N.record_outcome(again, "restart", graph())
    assert start["run_id"] == "run-ctl-r2" and start["need"] == run["need"] and "restarting from S1 as run run-ctl-r2" in message
    fresh = RunStore(tmp_path / "runs", "run-ctl-r2")  # created with the old run's settings and Stack & skills choices
    assert fresh.load_state()["run_settings"]["run_id"] == "run-ctl-r2" and fresh.load_state()["fresh_from"] == "run-ctl"
    assert N.next_run_id(store) == "run-ctl-r3"
    third = await N.run_stage("S1", run, caller)
    message, start = N.record_outcome(third, "stop", graph())
    assert start is None and "review S1 again (it is not redone)" in message
    assert not (store.path / "approvals" / f"G-INTAKE-decision-r{third['round']}.json").exists()  # no decision on the output
    resumed = N.resume_paused(store, "S1")
    assert resumed["round"] == third["round"] and "review again after Stop" in resumed["summary"]
    assert N.resume_paused(store, "S1") is None  # only once


async def test_plan_lineage_usage_and_progress(tmp_path):
    caller, run = llm(), run_settings(tmp_path, "run-view")
    store = N.store_for(run)
    store.update_state(run_settings=run)
    lines = []

    async def progress(line):
        lines.append(line)

    s1 = await N.run_stage("S1", run, caller, on_progress=progress)
    assert lines and lines[-1].startswith("S1 Intake ") and "work-classification done" in lines[-1] and "%" in lines[-1]
    assert "Tokens and cost of this stage:" in s1["summary"] and "calls" in s1["usage"]  # the scripted LLM writes no ledger
    plan = N.run_plan_table(store)
    assert "| S1 | Intake | G-INTAKE | waiting for review |" in plan and "| S2 | URS | G-URS | to do |" in plan
    N.record_previous(s1, graph({"gate_s1:lf-1": {"action_id": "approve", "reviewer": "po"}}), caller)
    assert "| S1 | Intake | G-INTAKE | approved |" in N.run_plan_table(store)
    assert "intake_approved" in N.lineage_table(store) and "r1 approve by po" in N.lineage_table(store)
    assert N.overall_progress(store, "delivery").startswith("Overall ▓") and "1 of 10 stages done" in N.overall_progress(store, "delivery")
    assert N.bar(1, 4, width=8) == "▓▓░░░░░░ 25%"


def test_usage_table_reads_the_ledger(tmp_path):
    (tmp_path / "ledger.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"run_id": "r1", "agent_id": "a01-urs-author", "cost_usd": 0.10, "usage": {"input_tokens": 1000, "output_tokens": 200}, "ts": "1"},
        {"run_id": "r1", "agent_id": "a02-urs-validator", "cost_usd": 0.05, "usage": {"input_tokens": 500, "output_tokens": 50}, "ts": "2"},
        {"run_id": "r1", "agent_id": "a18-architect", "cost_usd": 0.20, "usage": {"input_tokens": 2000, "output_tokens": 900}, "ts": "3"},
        {"run_id": "other", "agent_id": "a18-architect", "cost_usd": 9, "usage": {}, "ts": "4"}]), encoding="utf-8")
    store = SimpleNamespace(path=tmp_path / "r1", run_id="r1")
    table = N.usage_table(store)
    assert "| S2 URS | 2 | 1,500 | 250 | 0 / 0 | $0.15 |" in table and "| S4 Architecture | 1 | 2,000 | 900 |" in table
    assert "**$0.35**" in table and "$9" not in table
    assert N.fmt_usage(N.usage_of(N.read_ledger(tmp_path, "r1", since="2"))) == "2 agent calls · 2,500 input + 950 output tokens · $0.25"


def test_approved_stages_pass_their_gate_on_a_rerun():
    g = SimpleNamespace(run_id="lf-9", human_input_decisions=None)
    N.auto_approve(g, "gate_s3")
    assert g.human_input_decisions == {"gate_s3:lf-9": {"action_id": "approve", "auto": True}}
    assert N.injected_decision(g, "gate_s3")["action_id"] == "approve" and N.injected_decision(None, "x") == {}


def test_bad_input_is_explained():
    import pytest

    with pytest.raises(ValueError, match="agentic pack"):
        N.read_pack('{"text": "hello"}')


def test_flows_have_a_gate_with_both_outcomes_per_gate():
    flow = pipeline_flow(PIPELINE_FLOW)
    ids = {n["id"] for n in flow["data"]["nodes"]}
    for gate in ("gate_s1", "gate_s2", "gate_s3", "gate_s4", "gate_s5", "gate_deliver"):
        assert {gate, *(f"{gate}_{o}" for o in ("request_changes", "rerun", "restart", "stop", "reject"))} <= ids
    gate_node = next(n for n in flow["data"]["nodes"] if n["id"] == "gate_s4")
    assert gate_node["data"]["node"]["template"]["decisions"]["value"] == ["Approve", "Request Changes", "Rerun", "Restart", "Stop", "Reject"]
    assert {"need", "settings", "s1", "s5", "build", "deliver", "release", "summary", "out"} <= ids
    assert all("position" in n for n in flow["data"]["nodes"])
    bug = {n["id"] for n in pipeline_flow(BUGFIX_FLOW)["data"]["nodes"]}
    assert {"s1", "gate_s2b", "s7b", "gate_s7b", "deliver"} <= bug and "release" not in bug


def test_every_connection_is_in_the_editor_format():
    """The Langflow editor drops a connection whose handle strings differ from what it rebuilds from the fields."""
    from platform_core.langflow.flows import all_flows, handle_string

    for name, flow in all_flows().items():
        nodes = {n["id"]: n for n in flow["data"]["nodes"]}
        assert all(n["type"] == "genericNode" and "position" in n for n in nodes.values()), name
        for edge in flow["data"]["edges"]:
            th = edge["data"]["targetHandle"]
            field = nodes[edge["target"]]["data"]["node"]["template"][th["fieldName"]]
            rebuilt = handle_string({"type": field.get("type"), "fieldName": th["fieldName"], "id": edge["target"],
                                     "inputTypes": field.get("input_types")})
            assert edge["targetHandle"] == rebuilt and "FieldTypes" not in edge["targetHandle"], (name, edge["target"])
            assert edge["sourceHandle"] == handle_string(edge["data"]["sourceHandle"])
            assert edge["id"] == f"reactflow__edge-{edge['source']}{edge['sourceHandle']}-{edge['target']}{edge['targetHandle']}"


async def test_gate_card_is_readable_and_the_tag_carries_the_run(tmp_path):
    caller, run = llm(), run_settings(tmp_path, "run-card")
    store = N.store_for(run)
    store.update_state(run_settings=run)
    out = await N.run_stage("S1", run, caller)
    assert out["report"].startswith("# Intake")  # the stage output posted to the Playground
    text = N.pack_text(out)
    first = text.splitlines()[0]
    assert first.startswith("G-INTAKE · S1 · run run-card") and "To review: Check the work type" in text
    assert text.count("{") <= 2 and '"need"' not in text  # no raw settings dump, only the short tag
    back = N.read_pack(text)
    assert back["run"]["need"] == run["need"] and back["stage"] == "S1" and back["gate"] == "G-INTAKE"
    assert back["artifacts"] == out["artifacts"]  # hashes read from the gate request record
    assert N.read_pack(json.dumps({"run": run}))["run"]["run_id"] == "run-card"  # plain JSON still accepted


async def test_reworking_an_approved_stage_refreshes_its_approved_output(tmp_path):
    caller, run = llm(), run_settings(tmp_path, "run-rework2")
    first = await N.run_stage("S1", run, caller)
    N.record_previous(first, graph({"gate_s1:lf-1": {"action_id": "approve"}}), caller)
    store = RunStore(tmp_path / "runs", "run-rework2")
    assert N.has(store, "intake_approved")
    store.update_state(feedback={"S1": "call it leave-app"})
    again = await N.run_stage("S1", run, caller)
    assert again["round"] == 2
    store.write_artifact("intake_approved", {"stale": True})
    N.record_previous(again, graph({"gate_s1:lf-1": {"action_id": "approve"}}), caller)
    assert "stale" not in store.read_artifact("intake_approved")  # round 2 approval finalized again


async def test_runs_overview_for_the_inbox_side_bar(tmp_path):
    caller, run = llm(), run_settings(tmp_path, "run-side")
    store = N.store_for(run)
    s1 = await N.run_stage("S1", run, caller)
    N.record_previous(s1, graph({"gate_s1:lf-1": {"action_id": "approve"}}), caller)
    (tmp_path / "runs" / "ledger.jsonl").write_text(json.dumps(
        {"run_id": "run-side", "agent_id": "a11-intake", "cost_usd": 0.02, "usage": {"input_tokens": 900, "output_tokens": 120}}) + "\n",
        encoding="utf-8")
    [ov] = N.runs_overview(tmp_path / "runs")
    assert ov["run_id"] == "run-side" and ov["done"] == 1 and ov["total"] == 10
    assert ov["stages"][0] == {"stage": "S1", "title": "Intake", "status": "done", "detail": "", "activity": []} and ov["stages"][1]["status"] == "todo"
    assert ov["usage"][0]["stage"] == "S1" and ov["total_usage"]["input"] == 900 and ov["total_usage"]["cost"] == 0.02
    assert ov["status"] == "in progress"  # not the run store's "created"
    await N.run_stage("S2", run, caller)
    [ov] = N.runs_overview(tmp_path / "runs")
    assert ov["status"] == "waiting at G-URS" and ov["stages"][1]["status"] == "waiting"
    assert store.run_id == "run-side"


def test_playground_reports_show_diagrams_as_lists_and_wide_tables_as_blocks():
    from platform_core.chat_format import for_chat

    doc = "\n".join([
        "# Plan", "", "```mermaid", "flowchart LR", '    subgraph S7["S7 Backend · G-BE"]', '        be_1["be-1"]', "    end",
        '    subgraph S8["S8 Middleware · G-MW"]', '        mw_2["mw-2"]', "    end", "    be_1 --> mw_2", "```", "",
        "```mermaid", "erDiagram", "    users {", "        uuid id PK", "        string name", "    }",
        '    users ||--o{ orders : "user_id"', "```", "",
        "| Task | Stage | Agent | Skills | Scope | Budget | What |", "|---|---|---|---|---|---|---|",
        "| be-1 | S7 | a05 | fastapi-backend | `backend/**` | $1.00 | " + "Implement the endpoints with validation " * 3 + "|",
        "", "| NFR | Approach |", "|---|---|", "| NFR-1 | " + "short enough " * 10 + "|"])
    out = for_chat(doc)
    assert "```mermaid" not in out and "flowchart" not in out
    assert "- **S7 Backend · G-BE**: be-1" in out and "- Arrows: be-1 → mw-2" in out
    assert "- **users**: id (uuid, PK), name (string)" in out and "- users has many orders (user_id)" in out
    assert "- **be-1** · Stage: S7 · Agent: a05" in out and "  - What: Implement the endpoints" in out
    assert "| NFR | Approach |" in out  # a narrow table stays a table
    assert for_chat("```mermaid\nsequenceDiagram\n  A->>B: hi\n```") == "```mermaid\nsequenceDiagram\n  A->>B: hi\n```"


async def test_outputs_page_shows_every_output_of_a_run(tmp_path, monkeypatch):
    import asyncio
    import threading
    import urllib.error
    import urllib.request

    from platform_core.inbox.server import serve

    caller, run = llm(), run_settings(tmp_path, "run-out")
    store = N.store_for(run)
    store.update_state(run_settings={**run, "flow_id": ""})
    s1 = await N.run_stage("S1", run, caller)
    N.record_previous(s1, graph({"gate_s1:lf-1": {"action_id": "approve"}}), caller)
    await N.run_stage("S2", run, caller)
    (store.path / "docs").mkdir(exist_ok=True)
    (store.path / "docs" / "prerequisites.md").write_text("# Prerequisites (check, phase: all)\n", encoding="utf-8")
    (tmp_path / "runs" / N.FLOW_IDS_FILE).write_text(json.dumps({"agentic-delivery-pipeline": "flow-123"}), encoding="utf-8")
    monkeypatch.setenv("LANGFLOW_URL", "http://127.0.0.1:7860")

    out = N.run_outputs(tmp_path / "runs", "run-out")
    ids = [s["id"] for s in out["sections"]]
    assert ids[:4] == ["overview", "P", "S1", "S2"] and ids[-1] == "release"
    by_id = {s["id"]: s for s in out["sections"]}
    assert by_id["S1"]["status"] == "done" and by_id["S2"]["status"] == "waiting" and by_id["S3"]["markdown"] == "No output yet."
    assert by_id["S2"]["markdown"].startswith("# ") and by_id["P"]["status"] == "done" and "Lineage" in by_id["overview"]["markdown"]
    assert out["status"] == "waiting at G-URS" and out["langflow_url"] == "http://127.0.0.1:7860/flow/flow-123"
    store.update_state(run_settings={**run, "flow_id": "flow-own"})  # the flow recorded by Run Settings wins
    assert N.run_outputs(tmp_path / "runs", "run-out")["langflow_url"].endswith("/flow/flow-own")

    server = serve(tmp_path / "runs", port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    try:
        status, page = await asyncio.to_thread(get, "/outputs?run=run-out")
        assert status == 200 and "DOMPurify.sanitize(marked.parse(" in page
        assert 'id="side"' in page and "Hide side bar" in page and 'id="edge"' in page  # Langflow with a side bar to hide / show
        assert "function gateCard(" in page and "/api/pending" in page and "/api/decide" in page  # the run's approvals in it
        assert 'securityLevel: "strict"' in page  # agent text never runs as code
        status, body = await asyncio.to_thread(get, "/api/outputs?run=run-out")
        assert status == 200 and json.loads(body)["sections"][2]["id"] == "S1"
        assert (await asyncio.to_thread(get, "/api/outputs?run=..%2Fx"))[0] == 404
        status, page = await asyncio.to_thread(get, "/")
        assert "Outputs →" in page and page.count("function gateCard(") == 1  # the Inbox uses the same gate cards
    finally:
        server.shutdown()


def test_target_repository_rules(tmp_path):
    run = run_settings(tmp_path, "run-repo")
    assert N.target_repo(run) == str(tmp_path / "runs" / "run-repo" / "app")  # new development: a folder of the run's own
    assert N.target_repo(run, {"repo": "D:/GIT/kept"}) == "D:/GIT/kept"  # continuing with the field empty keeps it
    assert N.target_repo({**run, "repo": " D:/GIT/typed "}, {"repo": "D:/GIT/kept"}) == "D:/GIT/typed"
    for work in ("enhancement", "bug_fix", "hot_fix"):
        with pytest.raises(ValueError, match="set Repository in Run Settings"):
            N.target_repo({**run, "work_type": work})


async def test_phase_without_a_repository_builds_in_the_runs_own_folder(tmp_path, monkeypatch):
    from platform_core import memory, phases

    seen = {}

    def workspace_for(store, repo, *args, **kwargs):
        seen["repo"] = str(repo)
        return SimpleNamespace(topic="feature/initial-setup")

    async def run_build_phase(store, ws, llm, reviewer, **kwargs):
        return SimpleNamespace(status="completed", spent_usd=0.0, reason="")

    monkeypatch.setattr(phases, "workspace_for", workspace_for)
    monkeypatch.setattr(phases, "run_build_phase", run_build_phase)
    monkeypatch.setattr(memory, "MemoryKeeper", lambda store: SimpleNamespace(flush=lambda ws: None))
    run = run_settings(tmp_path, "run-norepo")  # Repository left empty, as in a PoC started from the Playground
    N.store_for(run).update_state(run_settings=run)
    out = await N._run_phase("build", run, llm=object())
    app = str(tmp_path / "runs" / "run-norepo" / "app")
    assert seen["repo"] == app and out["run"]["repo"] == app and app in out["summary"]
    assert N.store_for(run).load_state()["run_settings"]["repo"] == app  # later phases and reruns use the same folder
    with pytest.raises(ValueError, match="set Repository in Run Settings"):
        await N._run_phase("deliver", {**run_settings(tmp_path, "fix-norepo"), "work_type": "bug_fix"}, llm=object())
