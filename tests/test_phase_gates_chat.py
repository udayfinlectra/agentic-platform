"""The phases' own gates (G-BE, G-REVIEW, E1, E6, ...) are announced in the Playground chat when they open and when they are
decided; the decision itself stays in the run page's Approvals tab / the Approval Inbox."""

import asyncio
from types import SimpleNamespace

import pytest

from platform_core import gui_pipeline as N
from platform_core.gates import GateDecision, GateRequest
from tests.test_gui_pipeline import run_settings


def test_a_waiting_gate_says_what_to_check_where_to_decide_and_the_options(monkeypatch):
    monkeypatch.setenv("AGENTIC_INBOX_URL", "http://127.0.0.1:7870")
    req = GateRequest("G-TESTRUN", "S12", 2, "S12 Test run: 1 task(s) done\n- test-run: STILL FAILING: 3 failures",
                      allowed=("request_changes", "send_back", "reject"))
    title, text = N.phase_gate_message("poc-9", req)
    assert title == "G-TESTRUN waiting"
    assert "**G-TESTRUN is waiting for your decision** (S12 · round 2)" in text and "STILL FAILING" in text
    assert "To review: " + N.PHASE_GATE_HINTS["G-TESTRUN"] in text
    assert "http://127.0.0.1:7870/outputs?run=poc-9&tab=approvals" in text
    assert "Options: Request changes · Send back to Build · Reject." in text
    long = GateRequest("G-REVIEW", "S11", 1, "x" * 5000)
    shown = N.phase_gate_message("poc-9", long)[1]
    assert "x" * 1500 + " …" in shown and "x" * 1501 not in shown
    exact = N.phase_gate_message("poc-9", GateRequest("G-REVIEW", "S11", 1, "y" * 1500))[1]
    assert "y" * 1500 in exact and "…" not in exact  # exactly at the limit: not cut


def test_a_decided_gate_says_who_chose_what():
    be = GateRequest("G-BE", "S7", 1, "S7 Backend")
    assert N.phase_gate_message("r", be, GateDecision("approve", reviewer="uday")) == ("G-BE: Approve", "**G-BE: uday chose Approve** (S7)")
    e1 = GateRequest("E1", None, 1, "Task be-1 needs $1.00", allowed=("raise_budget", "stop"))
    title, text = N.phase_gate_message("r", e1, GateDecision("raise_budget", reviewer="uday", data={"amount": 10}))
    assert title == "E1: Raise budget" and text == "**E1: uday chose Raise budget** (+$10.00)"
    rev = GateRequest("G-REVIEW", "S11", 1, "S11 Review")
    title, text = N.phase_gate_message("r", rev, GateDecision("send_back", reviewer="tl", comment="the totals\nare wrong",
                                                              data={"tasks": ["be-comp-02"]}))
    assert title == "G-REVIEW: Send back to Build" and "**G-REVIEW: tl chose Send back to Build**: be-comp-02 (S11)" in text
    assert text.endswith("> the totals\n> are wrong")  # every line of a comment stays in the quote
    assert N.phase_gate_message("r", rev, GateDecision("approve", reviewer="tl", comment="z" * 900))[1].endswith("z" * 400 + " …")


def test_e6_words_its_own_options():
    e6 = GateRequest("E6", "S17", 1, "terraform plan replaces 1 resource", allowed=("accept", "send_back", "stop"))
    assert "Options: Accept · Send back (new Terraform plan) · Stop." in N.phase_gate_message("r", e6)[1]
    title, text = N.phase_gate_message("r", e6, GateDecision("send_back", reviewer="me", data={"tasks": ["be-1"]}))
    assert title == "E6: Send back (new Terraform plan)" and "be-1" not in text and "Build" not in text
    assert N.phase_gate_message("r", e6, GateDecision("accept", reviewer="me"))[0] == "E6: Accept"


class Inbox:
    """Writes its request at once (like InboxGates), then answers after `delay` seconds."""

    def __init__(self, events, decision=None, delay=0.01):
        self.events, self.decision, self.delay = events, decision or GateDecision("approve", reviewer="me"), delay

    async def request(self, req):
        self.events.append("inbox request written")
        await asyncio.sleep(self.delay)
        self.events.append("decided in the Inbox")
        return self.decision


async def test_waiting_is_posted_after_the_inbox_request_and_the_choice_after_acceptance():
    events = []

    async def notify(title, text):
        events.append(title)

    waiting = N.ChatGates(Inbox(events), "r", notify)
    decided = N.ChatGates(waiting, "r", notify, announce="decided", source=waiting)
    req = GateRequest("G-UX", "S6", 1, "S6 UX")
    assert (await decided.request(req)).decision == "approve"
    assert events == ["inbox request written", "G-UX waiting", "decided in the Inbox", "G-UX: Approve"]

    async def broken(title, text):
        raise RuntimeError("Langflow is gone")

    assert (await N.ChatGates(Inbox([]), "r", broken).request(req)).decision == "approve"  # posting failed, the gate did not


async def test_a_refused_choice_is_said_as_refused_and_still_fails():
    from platform_core.settings import GatePolicy, PolicyGates

    events = []

    async def notify(title, text):
        events.append((title, text))

    waiting = N.ChatGates(Inbox([], GateDecision("approve", reviewer="bob")), "r", notify)
    policy = PolicyGates(waiting, GatePolicy({"tech_lead": ["alice"]}, {"G-BE": {"role": "tech_lead"}}))
    decided = N.ChatGates(policy, "r", notify, announce="decided", source=waiting)
    with pytest.raises(PermissionError, match="does not hold the role"):
        await decided.request(GateRequest("G-BE", "S7", 1, "S7 Backend"))
    assert [t for t, _ in events] == ["G-BE waiting", "G-BE refused"]
    assert "bob's choice (Approve) was refused" in events[1][1] and "does not hold the role" in events[1][1]


async def test_a_gate_cancelled_by_a_stop_is_withdrawn_in_the_chat():
    events = []

    async def notify(title, text):
        events.append(title)

    gate = asyncio.ensure_future(N.ChatGates(Inbox([], delay=30), "r", notify).request(GateRequest("G-UI", "S9", 1, "S9 UI")))
    await asyncio.sleep(0.05)
    gate.cancel()
    with pytest.raises(asyncio.CancelledError):
        await gate
    await asyncio.sleep(0.01)  # the "withdrawn" post is fire and forget
    assert events == ["G-UI waiting", "G-UI withdrawn"]


async def test_a_phase_posts_its_gates_through_the_whole_gate_chain(tmp_path, monkeypatch):
    from platform_core import inbox, memory, phases

    async def run_build_phase(store, ws, llm, reviewer, **kwargs):  # the build scheduler asks one gate
        await reviewer.request(GateRequest("G-BE", "S7", 1, "S7 Backend: 1 task(s) done"))
        return SimpleNamespace(status="completed", spent_usd=0.0, reason="")

    monkeypatch.setattr(phases, "workspace_for", lambda store, repo, *a, **k: SimpleNamespace(topic="feature/initial-setup"))
    monkeypatch.setattr(phases, "run_build_phase", run_build_phase)
    monkeypatch.setattr(inbox, "InboxGates", lambda store: Inbox([]))
    monkeypatch.setattr(memory, "MemoryKeeper", lambda store: SimpleNamespace(flush=lambda ws: None))
    monkeypatch.setattr(N, "publish_docs", lambda *a, **k: [])
    run = run_settings(tmp_path, "run-chat")
    N.store_for(run).update_state(run_settings=run)
    said = []

    async def on_gate(title, text):
        said.append((title, text))

    out = await N._run_phase("build", run, llm=object(), on_gate=on_gate)
    assert out["stage"] == "build" and [t for t, _ in said] == ["G-BE waiting", "G-BE: Approve"]
    assert "Options: Approve · Request changes · Reject." in said[0][1]  # the decisions gates.yaml offers at G-BE
    said.clear()
    await N._run_phase("build", run, llm=object())  # without a chat (CLI, tests) nothing is posted
    assert said == []


async def test_the_waiting_message_links_a_one_gate_page_that_decides_it(tmp_path, monkeypatch):
    import json
    import threading
    import urllib.request

    from platform_core.inbox import InboxGates
    from platform_core.inbox.server import serve

    monkeypatch.setenv("AGENTIC_INBOX_URL", "http://127.0.0.1:7870")
    run = run_settings(tmp_path, "run-link")
    store = N.store_for(run)
    said = []

    async def notify(title, text):
        said.append(text)

    inbox = InboxGates(store, poll_s=0.01)
    gate = asyncio.ensure_future(N.ChatGates(inbox, "run-link", notify).request(
        GateRequest("E1", None, 1, "Task test-comp-06 needs $0.25", allowed=("raise_budget", "stop"))))
    await asyncio.sleep(0.05)
    item = inbox.stems[("E1", None, 1)]
    assert f"[Decide E1 now](http://127.0.0.1:7870/gate?id=run-link/{item})" in said[0] and "Raise budget · Stop" in said[0]
    server = serve(tmp_path / "runs", port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        page = urllib.request.urlopen(  # noqa: ASYNC210 - a test against a local server
            f"http://127.0.0.1:{port}/gate?id=run-link/{item}", timeout=5).read().decode()
        assert "gateCard(it, decided)" in page and "/api/pending" in page
        body = json.dumps({"id": f"run-link/{item}", "decision": "raise_budget", "reviewer": "me", "data": {"amount": 5}}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/decide", data=body, headers={"Content-Type": "application/json"})
        assert urllib.request.urlopen(req, timeout=5).status == 200  # noqa: ASYNC210
        decision = await asyncio.wait_for(gate, 5)
        assert decision.decision == "raise_budget" and decision.data["amount"] == 5
    finally:
        server.shutdown()
