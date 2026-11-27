"""Generic "LLM Agent" Langflow node.

The flow sets only an agent_id. Which vendor, model and key run it comes from config/llm.yaml
and environment variables, so switching vendor or key never requires editing a flow.
"""

from __future__ import annotations

import json

from lfx.custom import Component
from lfx.io import MessageTextInput, MultilineInput, Output
from lfx.schema.data import Data

from platform_core.llm import LLMRequest, default_gateway


class LLMAgentComponent(Component):
    display_name = "LLM Agent"
    description = "Runs one agent through the provider-agnostic gateway. Vendor, model and key come from config, not the flow."
    icon = "bot"
    name = "AgenticLLMAgent"

    inputs = [
        MessageTextInput(name="agent_id", display_name="Agent ID", value="default",
                         info="e.g. a01-urs-author; config/llm.yaml maps it to a profile, vendor and model"),
        MultilineInput(name="system_prompt", display_name="System prompt", value=""),
        MultilineInput(name="user_input", display_name="Input", value=""),
        MultilineInput(name="output_schema", display_name="Output JSON Schema", value="", advanced=True,
                       info="Leave empty for free text"),
        MessageTextInput(name="run_id", display_name="Run ID", value="", advanced=True),
    ]
    outputs = [Output(display_name="Result", name="result", method="run_agent")]

    async def run_agent(self) -> Data:
        schema = json.loads(self.output_schema) if (self.output_schema or "").strip() else None
        result = await default_gateway().run(
            LLMRequest(
                agent_id=self.agent_id or "default",
                system=self.system_prompt or "",
                user=str(self.user_input or ""),
                schema=schema,
                run_id=self.run_id or None,
            )
        )
        self.status = (
            f"{result.provider}/{result.model} · {result.usage.input_tokens}+{result.usage.output_tokens} tok · "
            f"${result.cost_usd:.4f}{' · fallback' if result.fallback_used else ''}"
        )
        return Data(data={
            "agent_id": result.agent_id,
            "output": result.data if result.data is not None else result.text,
            "profile": result.profile,
            "provider": result.provider,
            "model": result.model,
            "cost_usd": result.cost_usd,
            "attempts": result.attempts,
            "fallback_used": result.fallback_used,
        })
