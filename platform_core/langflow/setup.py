"""Write the platform's flows to workflows/langflow/*.json, upload (create or update) them into Langflow, wire executor + gates.

    python -m platform_core.langflow.setup                 # write the flow files, upload the flows, print their ids
    python -m platform_core.langflow.setup --export-only   # only write the flow files (Langflow need not be running)

Langflow also loads the flow files by itself when it starts (LANGFLOW_LOAD_FLOWS_PATH, and
LANGFLOW_LOAD_FLOWS_OVERWRITE_ON_NAME_MATCH=True to replace flows of the same name); uploading updates a running Langflow.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

from .client import LangflowClient
from .executor import LangflowExecutor
from .flows import BUDGET_GATE_FLOW, FLOW_FILES, STAGE_GATE_FLOW, TASK_FLOW, all_flows, export_flows
from .gates import LangflowGates, OnPending

STAGE = ("approve", "request_changes", "reject")
BUDGET = ("raise_budget", "stop")


@dataclass
class LangflowWiring:
    flow_ids: dict[str, str]
    executor: LangflowExecutor
    gates: LangflowGates


async def install_flows(client: LangflowClient) -> dict[str, str]:
    return {name: await client.upsert_flow(dump) for name, dump in all_flows().items()}


async def wire(client: LangflowClient, on_pending: OnPending | None = None, gate_timeout_s: float | None = None) -> LangflowWiring:
    ids = await install_flows(client)
    gates = LangflowGates(client, {STAGE: ids[STAGE_GATE_FLOW], BUDGET: ids[BUDGET_GATE_FLOW]},
                          on_pending=on_pending, timeout_s=gate_timeout_s)
    return LangflowWiring(ids, LangflowExecutor(client, ids[TASK_FLOW]), gates)


async def _main(export_only: bool = False) -> None:
    files = export_flows()
    print(f"flow files: {FLOW_FILES} ({', '.join(p.name for p in files.values())})")
    if export_only:
        return
    client = LangflowClient()
    if not await client.health():
        raise SystemExit(f"Langflow is not reachable at {client.base_url}")
    ids = await install_flows(client)
    for name, flow_id in ids.items():
        print(f"{name}: {flow_id}")
    await client.aclose()
    from ..gui_pipeline import DEFAULT_RUNS, FLOW_IDS_FILE

    runs = Path(DEFAULT_RUNS)
    runs.mkdir(parents=True, exist_ok=True)
    (runs / FLOW_IDS_FILE).write_text(json.dumps(ids, indent=2), encoding="utf-8")  # read by the Inbox outputs page


if __name__ == "__main__":
    import argparse

    from ..envfile import load_env

    parser = argparse.ArgumentParser(description="Write the platform flow files and upload the flows into Langflow")
    parser.add_argument("--export-only", action="store_true", help="only write workflows/langflow/*.json")
    args = parser.parse_args()
    load_env()
    asyncio.run(_main(export_only=args.export_only))
