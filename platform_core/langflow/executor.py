"""Scheduler executor that runs each task as a Langflow background job (task flow + LLM Agent node)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from ..scheduler import TaskContext, TaskOutcome
from .client import LangflowClient, LangflowError, output_of
from .flows import AGENT_NODE

Prompts = Callable[[TaskContext], tuple[str, str, dict[str, Any] | None]]


def default_prompts(ctx: TaskContext) -> tuple[str, str, dict[str, Any] | None]:
    """Placeholder until stage prompts live in agents/<id>/ (P3). Returns (system, user, schema)."""
    system = f"You are agent {ctx.task.agent_id} working on stage {ctx.task.stage} of run {ctx.run_id}."
    user = json.dumps({"task": ctx.task.id, "payload": ctx.task.payload, "attempt": ctx.attempt}, ensure_ascii=False)
    if ctx.feedback:
        user += f"\n\n<review_feedback>\n{ctx.feedback}\n</review_feedback>"
    return system, user, None


class LangflowExecutor:
    def __init__(self, client: LangflowClient, flow_id: str, prompts: Prompts = default_prompts, timeout_s: float = 900):
        self._client = client
        self._flow_id = flow_id
        self._prompts = prompts
        self._timeout = timeout_s

    async def __call__(self, ctx: TaskContext) -> TaskOutcome:
        system, user, schema = self._prompts(ctx)
        tweaks = {AGENT_NODE: {
            "agent_id": ctx.task.agent_id,
            "system_prompt": system,
            "output_schema": json.dumps(schema) if schema else "",
            "run_id": ctx.run_id,
        }}
        job = await self._client.start(self._flow_id, input_value=user,
                                       session_id=f"{ctx.run_id}-{ctx.task.id}-a{ctx.attempt}", tweaks=tweaks)
        status = await self._client.wait(job, timeout=self._timeout)
        state = str(status.get("status", "")).lower()
        if state != "completed":
            raise LangflowError(f"task {ctx.task.id}: Langflow job {job} ended {state!r}: {status.get('error') or ''}".strip())
        _, text = output_of(status)
        try:
            result = json.loads(text)
        except ValueError as exc:
            raise LangflowError(f"task {ctx.task.id}: output is not JSON: {text[:200]!r}") from exc
        return TaskOutcome(
            cost_usd=float(result.get("cost_usd", 0.0)),
            artifacts={ctx.task.id: {"output": result.get("output"), "provider": result.get("provider"),
                                     "model": result.get("model"), "langflow_job": job}},
            summary=f"{result.get('provider')}/{result.get('model')} via Langflow job {job}",
        )
