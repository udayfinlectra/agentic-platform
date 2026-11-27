"""End-to-end against a REAL Langflow server. Skipped unless AGENTIC_LIVE_LANGFLOW=1.

Start Langflow with the platform's components and every LLM profile on the offline fake vendor:

    $env:LANGFLOW_COMPONENTS_PATH="<repo>\\platform_components"; $env:PYTHONPATH="<repo>"
    $env:AGENTIC_LLM_PROFILE_AUTHOR="fake:scripted"   (same for CHECKER, CODER, MECHANICAL)
    .venv\\Scripts\\langflow run --backend-only

then:  $env:AGENTIC_LIVE_LANGFLOW="1"; pytest tests/live -q
"""

import asyncio
import json
import os
import time

import pytest

from platform_core.gates import RecordingGates
from platform_core.langflow import LangflowClient
from platform_core.langflow.setup import wire
from platform_core.runstore import RunStore
from platform_core.scheduler import Scheduler
from tests.test_scheduler import feature_plan

pytestmark = pytest.mark.skipif(os.environ.get("AGENTIC_LIVE_LANGFLOW") != "1", reason="needs a running Langflow")


async def test_feature_run_through_real_langflow(tmp_path):
    client = LangflowClient(poll_s=0.3)
    assert await client.health(), "Langflow is not reachable"
    decisions = {"G-ARCH": ["request_changes", "approve"]}
    waits = []

    async def on_pending(p):
        waits.append((p.gate, p.job_id))
        queue = decisions.get(p.gate, ["approve"])
        decision = queue.pop(0) if len(queue) > 1 else queue[0]
        comment = "Add an audit-log component" if decision == "request_changes" else "ok"
        asyncio.get_running_loop().call_later(0.2, lambda: asyncio.ensure_future(
            wiring.gates.decide(p.job_id, decision, comment, reviewer="live-test")))

    wiring = await wire(client, on_pending=on_pending, gate_timeout_s=120)
    store = RunStore.create(tmp_path, "run-live-1", work_type="enhancement")
    t0 = time.monotonic()
    result = await Scheduler(feature_plan(), wiring.executor, RecordingGates(wiring.gates, store), store=store,
                             max_parallel=4).run()
    elapsed = time.monotonic() - t0
    print(f"\nstatus={result.status} elapsed={elapsed:.1f}s gates_paused={len(waits)} max_concurrency={result.max_concurrency}")

    assert result.status == "completed", result.reason
    assert len(waits) == 10  # 9 stage gates + 1 rework round of G-ARCH, each a real SUSPENDED Langflow job
    arch = store.read_artifact("arch")
    assert arch["provider"] == "fake" and arch["langflow_job"]
    assert json.loads((store.path / "approvals" / "G-ARCH-decision-r1.json").read_text(encoding="utf-8"))["decision"] == "request_changes"
    assert result.max_concurrency >= 3
    await client.aclose()
