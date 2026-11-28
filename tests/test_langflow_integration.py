"""Scheduler + LangflowExecutor + LangflowGates against an in-memory Langflow API (no server needed)."""

import asyncio
import json

import httpx
import pytest

from platform_core.gates import GateRequest, RecordingGates
from platform_core.langflow import LangflowClient, LangflowError
from platform_core.langflow.flows import BUDGET_GATE_FLOW, BUGFIX_FLOW, PIPELINE_FLOW, STAGE_GATE_FLOW, TASK_FLOW
from platform_core.langflow.gates import review_pack
from platform_core.langflow.setup import wire
from platform_core.runstore import RunStore
from platform_core.scheduler import Scheduler
from tests.fake_langflow import FakeLangflow
from tests.test_scheduler import feature_plan


def client_for(fake):
    return LangflowClient("http://lf", http=httpx.AsyncClient(base_url="http://lf", transport=fake.transport()), poll_s=0.01)


async def auto(decisions):
    """on_pending callback that decides immediately: decisions maps gate -> list of (decision, comment)."""
    async def on_pending(p):
        queue = decisions.get(p.gate) or [("approve", "")]
        decision, comment = queue.pop(0) if len(queue) > 1 else queue[0]
        asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(wiring.gates.decide(p.job_id, decision, comment)))
    wiring = None

    def bind(w):
        nonlocal wiring
        wiring = w
    return on_pending, bind


async def test_flows_are_installed_once_and_updated_after():
    fake = FakeLangflow()
    client = client_for(fake)
    first = (await wire(client)).flow_ids
    second = (await wire(client)).flow_ids
    assert set(first) == {TASK_FLOW, STAGE_GATE_FLOW, BUDGET_GATE_FLOW, PIPELINE_FLOW, BUGFIX_FLOW} and first == second
    assert len(fake.flows) == 5 and all(f["locked"] for f in fake.flows.values())  # updated although locked, and locked again


async def test_executor_sends_agent_id_in_tweaks_and_parses_output():
    fake = FakeLangflow()
    client = client_for(fake)
    on_pending, bind = await auto({})
    wiring = await wire(client, on_pending=on_pending)
    bind(wiring)
    result = await Scheduler(feature_plan(), wiring.executor, wiring.gates).run()
    assert result.status == "completed"
    task_starts = [s for s in fake.starts if s["flow_id"] == wiring.flow_ids[TASK_FLOW]]
    assert {s["tweaks"]["agent"]["agent_id"] for s in task_starts} >= {"a18-architect", "a05-backend", "a07-ui"}
    assert all("provider" not in json.dumps(s["tweaks"]) for s in task_starts)  # flows never carry a vendor
    assert result.spent_usd == pytest.approx(0.1)


async def test_every_stage_gate_pauses_in_langflow_and_resumes():
    fake = FakeLangflow()
    client = client_for(fake)
    on_pending, bind = await auto({"G-ARCH": [("request_changes", "Add audit log"), ("approve", "")]})
    wiring = await wire(client, on_pending=on_pending)
    bind(wiring)
    result = await Scheduler(feature_plan(), wiring.executor, wiring.gates).run()
    assert result.status == "completed"
    assert len(fake.resumes) == 10  # 9 stage gates + one extra G-ARCH round
    assert {r["decision"]["action_id"] for r in fake.resumes} == {"approve", "request_changes"}
    arch_inputs = [s["input_value"] for s in fake.starts if s["tweaks"] and s["tweaks"]["agent"]["agent_id"] == "a18-architect"]
    assert "Add audit log" in arch_inputs[1]


async def test_reject_in_langflow_stops_the_run(tmp_path):
    fake = FakeLangflow()
    client = client_for(fake)
    store = RunStore.create(tmp_path, "run-1")
    on_pending, bind = await auto({"G-REQ": [("reject", "out of scope")]})
    wiring = await wire(client, on_pending=on_pending)
    bind(wiring)
    result = await Scheduler(feature_plan(), wiring.executor, RecordingGates(wiring.gates, store), store=store).run()
    assert result.status == "rejected" and "out of scope" in result.reason
    decision = json.loads((store.path / "approvals" / "G-REQ-decision-r1.json").read_text(encoding="utf-8"))
    assert decision["decision"] == "reject" and decision["comment"] == "out of scope" and decision["reviewer"] == "inbox"


async def test_failed_langflow_job_fails_the_task():
    fake = FakeLangflow(fail_tasks={"urs"})
    client = client_for(fake)
    wiring = await wire(client)
    result = await Scheduler(feature_plan(), wiring.executor, wiring.gates, max_attempts=2).run()
    assert result.status == "failed" and "urs failed after 2 attempts" in result.reason


async def test_decide_validates_the_decision():
    fake = FakeLangflow()
    client = client_for(fake)
    seen = []
    wiring = await wire(client, on_pending=lambda p: seen.append(p))
    task = asyncio.create_task(wiring.gates.request(GateRequest("G-URS", "S2", 1, "URS ready")))
    while not seen:
        await asyncio.sleep(0.01)
    with pytest.raises(LangflowError):
        await wiring.gates.decide(seen[0].job_id, "raise_budget")
    await wiring.gates.decide(seen[0].job_id, "approve", comment="looks good")
    decision = await task
    assert (decision.decision, decision.comment) == ("approve", "looks good")


def test_review_pack_lists_artifacts_and_choices():
    text = review_pack(GateRequest("G-ARCH", "S4", 2, "S4: 1 task(s) done", artifacts={"arch": "abcdef1234567890"}))
    assert "G-ARCH · round 2 · stage S4" in text and "arch: abcdef123456" in text
    assert "approve / request changes / reject" in text
