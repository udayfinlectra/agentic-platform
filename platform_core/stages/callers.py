"""How a stage calls one agent with one skill. Two interchangeable routes:

GatewayCaller   in-process, straight through the provider-agnostic LLM gateway
LangflowCaller  as a Langflow background job on the agentic-task flow (LLM Agent node)
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

from ..langflow.client import LangflowClient, LangflowError, output_of
from ..langflow.flows import AGENT_NODE
from ..llm import LLMGateway, LLMRequest


@dataclass(frozen=True)
class CallResult:
    data: Any
    cost_usd: float
    provider: str
    model: str


class AgentCaller(Protocol):
    async def call(self, agent_id: str, system: str, user: str, schema: dict[str, Any] | None, run_id: str | None) -> CallResult: ...


class GatewayCaller:
    def __init__(self, gateway: LLMGateway):
        self._gateway = gateway

    async def call(self, agent_id, system, user, schema, run_id) -> CallResult:
        result = await self._gateway.run(LLMRequest(agent_id=agent_id, system=system, user=user, schema=schema, run_id=run_id))
        return CallResult(result.data if schema is not None else result.text, result.cost_usd, result.provider, result.model)


class LangflowCaller:
    def __init__(self, client: LangflowClient, task_flow_id: str, timeout_s: float = 900):
        self._client = client
        self._flow_id = task_flow_id
        self._timeout = timeout_s

    async def call(self, agent_id, system, user, schema, run_id) -> CallResult:
        tweaks = {AGENT_NODE: {"agent_id": agent_id, "system_prompt": system,
                               "output_schema": json.dumps(schema) if schema else "", "run_id": run_id or ""}}
        job = await self._client.start(self._flow_id, input_value=user, session_id=f"{run_id or 'adhoc'}-{agent_id}", tweaks=tweaks)
        status = await self._client.wait(job, timeout=self._timeout)
        if str(status.get("status", "")).lower() != "completed":
            raise LangflowError(f"{agent_id}: Langflow job {job} ended {status.get('status')!r}")
        result = json.loads(output_of(status)[1])
        return CallResult(result.get("output"), float(result.get("cost_usd", 0.0)), result.get("provider", ""), result.get("model", ""))
