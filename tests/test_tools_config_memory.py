"""Scanner wiring (k6, trivy), gate/orchestration/sub-agent configuration, the A15 Memory Keeper and the Approval Inbox."""

import asyncio
import json
import threading
import urllib.error
import urllib.request

import pytest

from governance.git_naming import GitRules
from platform_core.gates import GateDecision, GateRequest, ScriptedGates
from platform_core.inbox import InboxGates, decide, pending
from platform_core.inbox.server import serve
from platform_core.memory import MemoryGates, MemoryKeeper, read_memory, redact
from platform_core.runstore import RunStore
from platform_core.settings import GatePolicy, Orchestration, PolicyGates, SubagentPolicy
from platform_core.tools import CommandResult, k6_script, run_k6, scan_trivy
from platform_core.workspace import Workspace

# ---- tools -------------------------------------------------------------------------------------


def test_k6_script_uses_the_strictest_p95_target_and_get_paths():
    script = k6_script("http://127.0.0.1:8000/", ["/api/a", "/health"], [{"metric": "p95 < 400 ms"}, {"metric": "p95 latency under 250 ms"}])
    assert '"http_req_duration": ["p(95)<250"]' in script and '"http_req_failed": ["rate<0.01"]' in script
    assert '"http://127.0.0.1:8000/api/a"' in script and "import http from 'k6/http';" in script
    assert "p(95)<500" in k6_script("http://x", [], [])  # default when no NFR names a latency


@pytest.mark.tools("k6")
def test_run_k6_maps_exit_codes(tmp_path):
    def runner_for(code):
        def runner(cmd, cwd, timeout):
            summary = next(c.split("=", 1)[1] for c in cmd if c.startswith("--summary-export="))
            with open(summary, "w", encoding="utf-8") as fh:
                json.dump({"metrics": {"http_req_duration": {"p(95)": 120.0, "avg": 40.0}, "http_req_failed": {"value": 0.0}}}, fh)
            return CommandResult(code, "", "")
        return runner
    ok = run_k6("// script", tmp_path / "a", runner_for(0))
    assert ok.status == "ok" and json.loads(ok.detail)["p95_ms"] == 120.0
    missed = run_k6("// script", tmp_path / "b", runner_for(99))
    assert missed.status == "findings" and "thresholds not met" in missed.findings[0]["issue"]
    assert run_k6("// script", tmp_path / "c", lambda c, w, t: CommandResult(2, "", "boom")).status == "error"


def test_tools_not_installed_are_not_run(tmp_path):
    assert run_k6("// s", tmp_path, lambda *a: CommandResult(0, "", "")).status == "not_run"
    assert scan_trivy("app:1", lambda *a: CommandResult(0, "", "")).status == "not_run"


@pytest.mark.tools("trivy")
def test_trivy_findings_are_classified():
    report = {"Results": [{"Target": "app:1 (debian)", "Vulnerabilities": [
        {"VulnerabilityID": "CVE-1", "PkgName": "openssl", "InstalledVersion": "1", "FixedVersion": "2", "Severity": "CRITICAL"},
        {"VulnerabilityID": "CVE-2", "PkgName": "zlib", "InstalledVersion": "1", "Severity": "HIGH"}]}]}
    seen = []
    res = scan_trivy("app:1", lambda cmd, cwd, t: seen.append(cmd) or CommandResult(0, json.dumps(report), ""))
    assert res.status == "findings" and [f["severity"] for f in res.findings] == ["critical", "major"]
    assert res.findings[0]["suggestion"] == "upgrade to 2" and seen[0][:2] == ["trivy", "image"]
    fs = scan_trivy(".", lambda cmd, cwd, t: seen.append(cmd) or CommandResult(0, "{}", ""), mode="fs")
    assert fs.status == "ok" and seen[-1][:2] == ["trivy", "fs"]


# ---- configuration ----------------------------------------------------------------------------


async def test_policy_gates_narrow_decisions_and_name_the_role():
    inner = ScriptedGates()
    gates = PolicyGates(inner, GatePolicy.load())
    await gates.request(GateRequest("E6", None, 1, "replace db", allowed=("accept", "send_back", "stop", "approve")))
    assert inner.requests[0].allowed == ("accept", "send_back", "stop")
    await gates.request(GateRequest("G-ARCH", "S4", 1, "arch"))
    assert inner.requests[1].data["reviewer_roles"] == ["tech_lead"] and inner.requests[1].data["waivable"] is False


async def test_policy_refuses_waivers_where_not_allowed_and_unknown_reviewers():
    policy = GatePolicy(roles={"tech_lead": ["alice"]}, gates={"G-BE": {"role": "tech_lead"}, "G-REVIEW": {"role": "tech_lead", "waivable": True}})
    with pytest.raises(ValueError, match="cannot be waived"):
        await PolicyGates(ScriptedGates(default=GateDecision("approve", "alice", data={"waivers": {"F-1": "x"}})), policy).request(
            GateRequest("G-BE", "S7", 1, "s"))
    await PolicyGates(ScriptedGates(default=GateDecision("approve", "alice", data={"waivers": {"F-1": "x"}})), policy).request(
        GateRequest("G-REVIEW", "S11", 1, "s"))
    with pytest.raises(PermissionError, match="bob"):
        await PolicyGates(ScriptedGates(default=GateDecision("approve", "bob")), policy).request(GateRequest("G-BE", "S7", 1, "s"))


def test_orchestration_and_subagent_config():
    orch = Orchestration.load()
    assert orch.scheduler_kwargs("release") == {"max_parallel": 2, "max_attempts": 1, "max_change_rounds": 3}
    assert orch.scheduler_kwargs("build")["max_parallel"] == 4 and orch.budget("fix", 0) == 3.0
    sub = SubagentPolicy.load()
    assert sub.own_branches and sub.depth == 1 and "db-migrations" in sub.splits["a05-backend"]
    assert sub.check("a05-backend", ["a", "b", "c", "d", "e"]) == ["a05-backend: 5 sub-agents exceed max_per_agent 4"]


# ---- memory ---------------------------------------------------------------------------------------


def test_redaction():
    text = redact("STRIPE_SECRET_KEY=sk_live_abcdefghijkl and token ghp_" + "a" * 30 + " and SESSION_SECRET: hunter22")
    assert "sk_live_abcdefghijkl" not in text and "ghp_" not in text and "hunter22" not in text
    assert "STRIPE_SECRET_KEY=[redacted]" in text


async def test_memory_keeper_records_decisions_and_commits_memory(tmp_path):
    store = RunStore.create(tmp_path / "runs", "run-7", work_type="hot_fix", topic_branch="hot_fix/login-500")
    ws = Workspace(tmp_path / "repo", tmp_path / "wt", "hot_fix/login-500", GitRules.load())
    ws.init_new("Leave app")
    ws.ensure_topic()
    keeper = MemoryKeeper(store)
    gates = MemoryGates(ScriptedGates({"G-FIX": [GateDecision("approve", "lead", comment="PASSWORD=supersecret ok")]}), keeper)
    await gates.request(GateRequest("G-FIX", "S7b", 1, "fix"))
    store.write_artifact("architecture_approved", {"stack": {"backend": "fastapi"}, "components": [
        {"id": "COMP-01", "name": "Leave", "kind": "backend", "module_path": "backend/app/leave/", "responsibility": "leave"}],
        "endpoints": [{"method": "GET", "path": "/api/leave", "component_id": "COMP-01"}],
        "data_model": [{"table": "leave", "fields": [{"name": "id"}]}], "threats": [{"id": "THR-001", "title": "IDOR", "mitigation": "owner check",
                                                                                     "test_id": "SEC-TEST-001"}]})
    store.write_artifact("perf_report", {"load_test": {"status": "ok", "detail": json.dumps({"p95_ms": 210.0})}})
    store.write_artifact("pull_request", {"status": "not_pushed"})
    (store.path / "docs").mkdir()
    (store.path / "docs" / "infra.md").write_text("# Infra\n", encoding="utf-8")

    commit = keeper.flush(ws)
    assert commit and ws.git("log", "-1", "--format=%s", ws.topic).startswith("docs(memory)")
    mem = read_memory(ws.repo)
    assert {"state.json", "decisions.md", "architecture.json", "architecture.md", "modules.md", "security.md", "perf-baseline.json",
            "infra.md", "runs/run-7/summary.md"} <= set(mem["files"])
    assert mem["state"]["open_hotfix_backmerges"] == ["hot_fix/login-500"] and mem["perf_baseline"]["p95_ms"] == 210.0
    decisions = (ws.repo / ".agentic/memory/decisions.md").read_text(encoding="utf-8")
    assert "**G-FIX** round 1: approve by lead" in decisions and "supersecret" not in decisions
    assert keeper.flush(ws) is None  # nothing changed -> no empty commit


# ---- approval inbox -------------------------------------------------------------------------------


async def test_inbox_gates_wait_for_the_page_decision(tmp_path):
    store = RunStore.create(tmp_path, "run-1", need="n", work_type="new_development", topic_branch="feature/initial-setup")
    gates = InboxGates(store, poll_s=0.01, timeout_s=5)
    waiting = asyncio.ensure_future(gates.request(GateRequest("G-DELIVERY", "S16", 1, "scope?", data={"x": 1})))
    for _ in range(100):
        if pending(tmp_path):
            break
        await asyncio.sleep(0.01)
    item = pending(tmp_path)[0]
    assert item["gate"] == "G-DELIVERY" and item["id"] == "run-1/0001-G-DELIVERY-r1"
    with pytest.raises(ValueError, match="not allowed"):
        decide(tmp_path, item["id"], "accept", "me")
    decide(tmp_path, item["id"], "approve", "me", data={"scope": "skip"})
    decision = await waiting
    assert decision.decision == "approve" and decision.data == {"scope": "skip"} and pending(tmp_path) == []
    with pytest.raises(FileExistsError):
        decide(tmp_path, item["id"], "approve", "me")


async def test_inbox_web_api(tmp_path):
    store = RunStore.create(tmp_path, "run-2", need="n", work_type="new_development", topic_branch="feature/initial-setup")
    store.write_artifact("infra", {"plan": "ok"})
    gates = InboxGates(store, poll_s=0.01, timeout_s=10)
    waiting = asyncio.ensure_future(gates.request(GateRequest("E6", None, 1, "replace db", {"infra": "h"}, ("accept", "send_back", "stop"))))
    await asyncio.sleep(0.05)
    server = serve(tmp_path, port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def call(path, body=None, origin=None):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", **({"Origin": origin} if origin else {})})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    try:
        status, page = await asyncio.to_thread(call, "/")
        assert status == 200 and "Approval Inbox" in page
        status, items = await asyncio.to_thread(call, "/api/pending")
        item = json.loads(items)[0]
        assert item["gate"] == "E6" and item["artifacts"] == ["infra"]
        assert json.loads((await asyncio.to_thread(call, "/api/artifact?run=run-2&name=infra"))[1]) == {"plan": "ok"}
        assert (await asyncio.to_thread(call, "/api/artifact?run=..&name=x"))[0] == 400
        body = {"id": item["id"], "decision": "accept", "reviewer": "me", "comment": ""}
        assert (await asyncio.to_thread(call, "/api/decide", body))[0] == 400  # a reason is required
        assert (await asyncio.to_thread(call, "/api/decide", {**body, "comment": "ok"}, "https://evil.example"))[0] == 403
        assert (await asyncio.to_thread(call, "/api/decide", {**body, "comment": "planned migration"}))[0] == 200
        decision = await waiting
        assert decision.decision == "accept" and decision.comment == "planned migration"
    finally:
        server.shutdown()
