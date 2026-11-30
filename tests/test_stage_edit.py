"""Edit a waiting stage's output and approve it; fix a failed stage by hand or with the fixer agent, then approve."""

import copy
import json
import threading
import urllib.error
import urllib.request

import pytest

from governance.urs_checks import check_urs, failures
from platform_core import gui_pipeline as N
from platform_core import stage_edit as E
from platform_core.stages.base import failed_with
from platform_core.stages.callers import GatewayCaller
from tests import test_requirements_stage as R
from tests.test_gui_pipeline import graph, run_settings

URS = R.APPROVED_URS


def waiting_s2(tmp_path, run_id="run-edit"):
    run = run_settings(tmp_path, run_id)
    store = N.store_for(run)
    digest = store.write_artifact("urs", copy.deepcopy(URS))
    store.write_gate_request("G-URS", 1, {"stage": "S2", "summary": "S2 G-URS: draft", "artifacts": {"urs": digest},
                                          "allowed": ["approve", "request_changes", "reject"], "data": {}, "via": "langflow"})
    return run, store


def failed_s2(tmp_path):
    run = run_settings(tmp_path, "run-fail")
    N.store_for(run)
    broken = copy.deepcopy(URS)
    broken["requirements"] = []  # the checks object to a URS without requirements
    pack = N.failed_stage_pack("S2", run, failed_with("URS not accepted after 2 attempts (E2)", {"urs": broken}))
    return run, N.store_for(run), pack


def test_the_fixture_passes_the_urs_checks():
    assert failures(check_urs(URS)) == []


def test_edit_a_waiting_output_and_approve_it(tmp_path):
    run, store = waiting_s2(tmp_path)
    st = E.status(store, "S2")
    assert st["editable"] and not st["failed"] and json.loads(st["text"])["title"] == URS["title"]
    edited = json.loads(st["text"])
    edited["title"] = "Expense tracker (edited)"
    with pytest.raises(ValueError, match="not valid JSON"):
        E.save(store, "S2", "{broken", "po")
    bad = {**edited, "requirements": []}
    with pytest.raises(ValueError, match="does not pass the checks"):
        E.save(store, "S2", json.dumps(bad), "po")
    out = E.save(store, "S2", json.dumps(edited), "po")
    assert out["saved"] and store.read_artifact("urs")["title"] == "Expense tracker (edited)"
    req = json.loads((store.path / "approvals" / "G-URS-request-r1.json").read_text(encoding="utf-8"))
    assert req["artifacts"]["urs"] == out["sha256"] and "edited on the run page by po" in req["summary"]
    pack = N.read_pack(N.pack_text({"run": run, "stage": "S2", "gate": "G-URS", "round": 1}))
    N.record_previous(pack, graph())  # Approve on the canvas takes the edited version
    assert store.read_artifact("urs_approved")["title"] == "Expense tracker (edited)"
    assert not E.status(store, "S2")["editable"]  # approved: later stages use it


def test_a_failed_stage_is_fixed_by_hand_then_approved(tmp_path):
    run, store, pack = failed_s2(tmp_path)
    st = E.status(store, "S2")
    assert st["editable"] and st["failed"] and st["problems"] and "E2" in st["error"]
    with pytest.raises(N.FailedStageApproval):
        N.record_previous(N.read_pack(N.pack_text(pack)), graph())
    assert E.save(store, "S2", json.dumps(URS), "po", how="fixed by hand")["fixed"]
    assert E.status(store, "S2")["fixed"]
    again = N.fixed_waiting_pack(store, "S2", run)  # the flow run again shows the fixed output at the gate, not redone
    assert again and again["fixed"]
    N.record_previous(N.read_pack(N.pack_text(pack)), graph())  # Approve now continues with the fix
    assert store.read_artifact("urs_approved")["title"] == URS["title"]


async def test_the_fixer_agent_repairs_the_output_until_it_passes(tmp_path):
    _run, store, _ = failed_s2(tmp_path)
    seen = []

    def script(call):
        seen.append(call.user)
        if len(seen) == 1:  # first answer still breaks the checks: tried again with the remaining problems
            return {"output": {**URS, "requirements": []}, "changes": ["nothing useful"]}
        return {"output": copy.deepcopy(URS), "changes": ["restored the requirements"]}

    out = await E.agent_fix(store, "S2", "po", comment="keep the title", caller=GatewayCaller(R.gateway_with(script)))
    assert out["fixed"] and out["changes"] == ["restored the requirements"] and len(seen) == 2
    assert "<problems>" in seen[0] and "keep the title" in seen[0]
    assert E.status(store, "S2")["fixed"] and store.read_artifact("urs")["requirements"]


async def test_a_stage_that_failed_without_output_can_only_be_rerun(tmp_path):
    run = run_settings(tmp_path, "run-noout")
    N.store_for(run)
    N.failed_stage_pack("S2", run, RuntimeError("the model provider refused"))
    st = E.status(N.store_for(run), "S2")
    assert not st["editable"] and "no output yet" in st["reason"]


def test_endpoints_save_and_refuse(tmp_path):
    from platform_core.inbox.server import serve

    waiting_s2(tmp_path, "run-api")
    server = serve(tmp_path / "runs", port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    try:
        status, st = call("/api/stage?run=run-api&stage=S2")
        assert status == 200 and st["editable"]
        status, out = call("/api/stage/save", {"run": "run-api", "stage": "S2", "text": "{}", "reviewer": "po"})
        assert status == 400 and "does not pass the checks" in out["error"]
        status, out = call("/api/stage/save", {"run": "run-api", "stage": "S2", "text": st["text"], "reviewer": "po"})
        assert status == 200 and out["saved"]
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/outputs?run=run-api", timeout=5).read().decode()
        assert "stageEditor" in page and "Fix with agent" in page
    finally:
        server.shutdown()
