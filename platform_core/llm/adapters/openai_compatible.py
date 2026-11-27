"""OpenAI and any OpenAI-compatible server (Ollama, vLLM, LM Studio, gateways), via the `openai` SDK.

Options (per provider in config/llm.yaml):
  max_tokens_param:  "max_completion_tokens" (default, OpenAI) or "max_tokens" (most compatible servers)
  strict_schema:     true (default) sends json_schema with strict=true; false for servers without strict mode
  reasoning_effort:  true to forward the profile's effort as reasoning_effort (models that support it)
"""

from __future__ import annotations

from typing import Any

import openai

from ..errors import CredentialMissing, LLMError, ProviderUnavailable
from ..types import ProviderCall, ProviderReply, Usage
from .base import ProviderAdapter

_STOP = {"stop": "end", "length": "max_tokens", "content_filter": "refusal"}
_EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}


class OpenAICompatibleAdapter(ProviderAdapter):
    def __init__(self, provider, api_key, client: Any = None):
        super().__init__(provider, api_key, client)
        if client is None:
            client = openai.AsyncOpenAI(api_key=api_key or "not-needed", base_url=provider.base_url)
        self._client = client

    def _request(self, call: ProviderCall) -> dict[str, Any]:
        opts = self.provider.options
        req: dict[str, Any] = {
            "model": call.model,
            "messages": [{"role": "system", "content": call.system}, {"role": "user", "content": call.user}],
            opts.get("max_tokens_param", "max_completion_tokens"): call.max_tokens,
        }
        if call.schema:
            req["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": call.schema, "strict": bool(opts.get("strict_schema", True))},
            }
        if call.effort and opts.get("reasoning_effort"):
            req["reasoning_effort"] = _EFFORT.get(call.effort, "medium")
        return req

    async def complete(self, call: ProviderCall) -> ProviderReply:
        try:
            resp = await self._client.chat.completions.create(**self._request(call))
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            raise CredentialMissing(f"{self.provider.name} rejected the key ({exc.status_code})") from exc
        except openai.RateLimitError as exc:
            raise ProviderUnavailable(f"{self.provider.name} rate limited") from exc
        except openai.APIConnectionError as exc:
            raise ProviderUnavailable(f"{self.provider.name} connection error: {exc}") from exc
        except openai.APIStatusError as exc:
            if exc.status_code >= 500:
                raise ProviderUnavailable(f"{self.provider.name} server error {exc.status_code}") from exc
            raise LLMError(f"{self.provider.name} error {exc.status_code}: {exc.message}") from exc

        choice = resp.choices[0]
        message = choice.message
        stop = _STOP.get(choice.finish_reason, "other")
        if getattr(message, "refusal", None):
            stop = "refusal"
        usage = resp.usage
        details = getattr(usage, "prompt_tokens_details", None) if usage else None
        return ProviderReply(
            text=message.content or "",
            usage=Usage(
                input_tokens=(usage.prompt_tokens or 0) if usage else 0,
                output_tokens=(usage.completion_tokens or 0) if usage else 0,
                cache_read_tokens=(getattr(details, "cached_tokens", 0) or 0) if details else 0,
            ),
            stop_reason=stop,
            model=resp.model,
            request_id=getattr(resp, "id", None),
            raw_stop_reason=choice.finish_reason,
        )
