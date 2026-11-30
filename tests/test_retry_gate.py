"""A design stage that fails waits at its gate for a retry instead of ending the flow: Rerun / Request Changes retry it with the
error as guidance, Approve is refused."""

import json

import pytest

from platform_core import gui_pipeline as N
from tests.test_gui_pipeline import graph, run_settings


def failed(tmp_path):
    run = run_settings(tmp_path, "run-retry")
    N.store_for(run)
    error = RuntimeError("Plan not accepted after 2 attempts (E2). Last problems:\n- P05 FR coverage: FR-013 has no build task")
    return run, N.failed_stage_pack("S5", run, error)


def test_a_failed_stage_opens_its_gate_with_the_error(tmp_path):
    run, pack = failed(tmp_path)
    assert pack["failed"] and pack["gate"] == "G-PLAN" and pack["round"] == 1 and "FR-013" in pack["summary"]
    store = N.store_for(run)
    req = json.loads((store.path / "approvals" / "G-PLAN-request-r1.json").read_text(encoding="utf-8"))
    assert req["data"]["failed"] and "FR-013" in req["data"]["error"]
    assert any(e["event"] == "stage_failed" for e in store.events())
    back = N.read_pack(N.pack_text(pack))  # the gate's branches see that the stage failed
    assert back["failed"] and back["stage"] == "S5"


def test_approve_on_a_failed_stage_is_refused(tmp_path):
    run, pack = failed(tmp_path)
    with pytest.raises(N.FailedStageApproval, match="nothing to approve at G-PLAN"):
        N.record_previous(N.read_pack(N.pack_text(pack)), graph())
    assert not (N.store_for(run).path / "approvals" / "G-PLAN-decision-r1.json").exists()


def test_rerun_retries_with_the_error_as_guidance(tmp_path):
    run, pack = failed(tmp_path)
    text, start = N.record_outcome(N.read_pack(N.pack_text(pack)), "rerun", graph())
    assert start is not None and "rerunning S5" in text
    feedback = N.store_for(run).load_state()["feedback"]["S5"]
    assert feedback.startswith("The previous attempt failed:") and "FR-013" in feedback


def test_request_changes_keeps_the_comment_and_adds_the_error(tmp_path):
    run, pack = failed(tmp_path)
    g = graph({"gate_s5:lf-1": {"action_id": "request_changes", "comment": "give the worker its own tasks"}})
    N.record_outcome(N.read_pack(N.pack_text(pack)), "request_changes", g)
    feedback = N.store_for(run).load_state()["feedback"]["S5"]
    assert feedback.startswith("give the worker its own tasks") and "The previous attempt failed:" in feedback
