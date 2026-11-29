"""Stop, resume and start fresh at any time (platform_core.run_control), costs that include the phases, the run card's
statuses, the application's documents in its repository, and the Inbox routes for all of it."""

import asyncio
import json
import threading
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from platform_core import gui_pipeline as N
from platform_core import run_control as RC
from platform_core.inbox.gates import pending
from platform_core.inbox.server import serve
from platform_core.runstore import RunStore
from platform_core.scheduler import RunResult


class StubLangflow:
    """The few Langflow calls run_control makes: job status, stop a job, start the flow."""

    def __init__(self, states=None):
        self.states, self.started, self.stopped = dict(states or {}), [], []

    async def status(self, job):
        if job not in self.states:
            raise RuntimeError("404 not found")
        return {"status": self.states[job]}

    async def stop_job(self, job):
        self.stopped.append(job)
        self.states[job] = "cancelled"
        return True

    async def start(self, flow_id, need, session_id, tweaks=None):
        self.started.append((flow_id, need, session_id, tweaks))
        job = f"job-{len(self.started)}"
        self.states[job] = "in_progress"
        return job

    async def aclose(self):
        return None


def make_run(tmp_path, run_id="run-c", **settings):
    runs = tmp_path / "runs"
    store = RunStore.create(runs, run_id, need="Track expenses", work_type="new_development", topic_branch="feature/initial-setup")
    store.update_state(run_settings={"run_id": run_id, "need": "Track expenses", "work_type": "new_development", "repo": "",
                                     "build_budget": 10.0, "runs_dir": str(runs), "topic": "feature/initial-setup",
                                     "flow_id": "flow-1", **settings})
    return store


async def test_stop_sets_the_flag_and_cancels_the_running_job(tmp_path):
    store = make_run(tmp_path)
    store.update_state(langflow_job="job-9")
    client = StubLangflow({"job-9": "in_progress"})
    out = await RC.stop(tmp_path / "runs", "run-c", "uday", client=client)
    assert out["job_cancelled"] is True and client.stopped == ["job-9"]
    assert RC.stop_reason(store).startswith("stopped by uday")
    assert N.run_card(tmp_path / "runs", "run-c")["status"] == "stopped by uday"


async def test_resume_refuses_while_running_then_continues_with_the_same_run_id(tmp_path):
    store = make_run(tmp_path)
    store.update_state(langflow_job="job-9", control={"stop": {"by": "uday", "at": "now"}})
    client = StubLangflow({"job-9": "suspended"})
    with pytest.raises(ValueError, match="still running"):
        await RC.resume(tmp_path / "runs", "run-c", "uday", client=client)
    client.states["job-9"] = "cancelled"
    inbox = store.path / "inbox"
    inbox.mkdir()
    (inbox / "0001-E1-r1.json").write_text(json.dumps({"run_id": "run-c", "gate": "E1", "allowed": ["raise_budget", "stop"],
                                                       "asked_at": "x"}), encoding="utf-8")
    assert len(pending(tmp_path / "runs")) == 1
    out = await RC.resume(tmp_path / "runs", "run-c", "uday", client=client)
    assert out["superseded"] == ["0001-E1-r1"] and pending(tmp_path / "runs") == []  # the resumed run asks again
    assert RC.stop_reason(store) is None and store.load_state()["langflow_job"] == out["job"]
    flow, need, session, tweaks = client.started[0]
    assert (flow, need, session) == ("flow-1", "Track expenses", "run-c") and tweaks["settings"]["run_id"] == "run-c"


async def test_start_fresh_keeps_the_need_settings_and_choices_but_not_the_old_app_folder(tmp_path):
    store = make_run(tmp_path, repo=str(tmp_path / "runs" / "run-c" / "app"))
    (store.path / "overrides").mkdir()
    (store.path / "overrides" / "choices.json").write_text('{"app_type": "desktop"}', encoding="utf-8")
    client = StubLangflow()
    out = await RC.fresh(tmp_path / "runs", "run-c", "uday", client=client)
    new = RunStore(tmp_path / "runs", "run-c-r2")
    assert out["run_id"] == "run-c-r2" and new.load_state()["fresh_from"] == "run-c"
    assert json.loads((new.path / "overrides" / "choices.json").read_text(encoding="utf-8")) == {"app_type": "desktop"}
    assert new.load_state()["run_settings"]["repo"] == ""  # the new run builds in its own folder
    assert client.started[0][2] == "run-c-r2" and store.load_state()["status"] == "restarted"


def test_costs_include_the_phases_but_not_restarted_runs(tmp_path):
    runs = tmp_path / "runs"
    RunStore.create(runs, "run-c", need="x", work_type="new_development", topic_branch="")
    lines = [{"run_id": "run-c", "agent_id": "a01-urs-author", "cost_usd": 1.0},
             {"run_id": "run-c-build", "agent_id": "a05-backend", "cost_usd": 5.0},
             {"run_id": "run-c-delivery", "agent_id": "a08-code-review", "cost_usd": 2.0},
             {"run_id": "run-c-r2", "agent_id": "a01-urs-author", "cost_usd": 9.0}]
    (runs / "ledger.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    card = N.run_card(runs, "run-c")
    assert card["total_usage"]["cost"] == 8.0
    assert {u["stage"]: u["cost"] for u in card["usage"]} == {"S2": 1.0, "build": 5.0, "deliver": 2.0}


def test_run_card_shows_running_failed_and_phase_progress(tmp_path):
    store = make_run(tmp_path)
    runs = tmp_path / "runs"
    N.mark_running(store, "S2")
    card = N.run_card(runs, "run-c")
    assert card["stages"][1]["status"] == "running" and card["status"] == "running URS"
    N.mark_finished(store, "S2", RuntimeError("the validator still objects"))
    s2 = N.run_card(runs, "run-c")["stages"][1]
    assert s2["status"] == "failed" and "validator still objects" in s2["detail"]
    store.append_event({"event": "run_started", "run_id": "run-c-build", "tasks": 3})
    store.append_event({"event": "task_done", "run_id": "run-c-build", "task": "be-1"})
    (store.path / "inbox").mkdir()
    (store.path / "inbox" / "0001-G-BE-r1.json").write_text(json.dumps({"run_id": "run-c", "gate": "G-BE", "stage": "S7",
                                                                       "allowed": ["approve"], "asked_at": "x"}), encoding="utf-8")
    build = next(s for s in N.run_card(runs, "run-c")["stages"] if s["stage"] == "build")
    assert build["status"] == "waiting" and build["detail"] == "1 of 3 tasks, waiting at G-BE"
    section = next(s for s in N.run_outputs(runs, "run-c")["sections"] if s["id"] == "build")
    assert section["status"] == "waiting" and section["detail"] == "1 of 3 tasks, waiting at G-BE"  # the run page shows it


def test_approved_documents_are_committed_into_the_apps_docs_folder(tmp_path):
    from platform_core.workspace import Workspace

    store = make_run(tmp_path)
    (store.path / "docs" / "architecture").mkdir(parents=True)
    (store.path / "docs" / "urs.md").write_text("# URS\n", encoding="utf-8")
    (store.path / "docs" / "architecture" / "overview.md").write_text("# Architecture\n", encoding="utf-8")
    (store.path / "docs" / "prerequisites.md").write_text("# This machine\n", encoding="utf-8")
    ws = Workspace(tmp_path / "app", tmp_path / "wt", "feature/initial-setup")
    ws.init_new("Expenses")
    assert N.publish_docs(store, ws, "design approved") == ["docs/architecture/overview.md", "docs/urs.md"]
    files = ws.git("ls-tree", "-r", "--name-only", "feature/initial-setup").splitlines()
    assert "docs/urs.md" in files and "docs/architecture/overview.md" in files and "docs/prerequisites.md" not in files
    assert "approved documents of run run-c" in ws.git("log", "-1", "--format=%s", "feature/initial-setup")
    assert N.publish_docs(store, ws, "again") == []  # nothing changed: no new commit
    assert "docs" in N.output_map(store) and str(tmp_path / "runs" / "run-c" / "app") in N.output_map(store)


async def test_a_stopped_phase_ends_cleanly_and_says_how_to_continue(tmp_path, monkeypatch):
    from platform_core import memory, phases

    monkeypatch.setattr(phases, "workspace_for", lambda store, repo, *a, **k: SimpleNamespace(topic="feature/x", branches=lambda: set()))
    async def stopped(*args, **kwargs):
        return RunResult("stopped", "stopped by uday at now", 1.5, 10.0, {}, {}, 1)
    monkeypatch.setattr(phases, "run_build_phase", stopped)
    monkeypatch.setattr(memory, "MemoryKeeper", lambda store: SimpleNamespace(flush=lambda ws: None))
    store = make_run(tmp_path)
    out = await N.run_phase("build", store.load_state()["run_settings"], llm=object())
    assert out["stopped"] and "Resume continues from here" in out["summary"] and "$1.50" in out["summary"]
    assert store.load_state().get("running") is None  # no longer shown as running


def test_inbox_routes_for_run_control_and_live_messages(tmp_path):
    store = make_run(tmp_path, flow_id="")
    server = serve(tmp_path / "runs", port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    try:
        status, out = call("/api/run/stop", {"run": "run-c", "reviewer": "uday"})
        assert status == 200 and out["stopped"] and RC.stop_reason(store).startswith("stopped by uday")
        status, out = call("/api/run/resume", {"run": "run-c", "reviewer": "uday"})
        assert status == 400 and "flow is not known" in out["error"]
        status, out = call("/api/messages?run=run-c")
        assert status == 200 and out["messages"] == [] and "not known" in out["error"]
        assert call("/api/run/stop", {"run": "../x"})[0] == 400
        status, page = 200, urllib.request.urlopen(f"http://127.0.0.1:{port}/outputs?run=run-c", timeout=5).read().decode()
        assert 'id="c-stop"' in page and 'id="tab-live"' in page and "/api/messages" in page
    finally:
        server.shutdown()
        asyncio.set_event_loop(asyncio.new_event_loop())
