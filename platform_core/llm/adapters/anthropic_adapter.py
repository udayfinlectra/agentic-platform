"""Anthropic (Claude) adapter, using the official `anthropic` SDK.

- Streaming with get_final_message(), so large max_tokens never hit HTTP timeouts.
- Structured output via output_config.format; depth via output_config.effort (set explicitly:
  Claude Opus 5.5 defaults to "medium"). No temperature / thinking parameters are sent.
- The stable system prompt is marked for prompt caching.
- Server-side refusal fallbacks ("default" routing) are on unless options.server_side_fallback is false.
"""

from __future__ import annotations

from typing import Any

import anthropic

from ..errors import CredentialMissing, LLMError, ProviderUnavailable
from ..types import ProviderCall, ProviderReply, Usage
from .base import ProviderAdapter

FALLBACK_BETA = "server-side-fallback-2026-07-01"
_STOP = {"end_turn": "end", "stop_sequence": "end", "max_tokens": "max_tokens", "refusal": "refusal"}


class AnthropicAdapter(ProviderAdapter):
    def __init__(self, provider, api_key, client: Any = None):
        super().__init__(provider, api_key, client)
        if client is None:
            kwargs: dict[str, Any] = {"api_key": api_key}
            if provider.base_url:
                kwargs["base_url"] = provider.base_url
            client = anthropic.AsyncAnthropic(**kwargs)
        self._client = client

    def _request(self, call: ProviderCall) -> dict[str, Any]:
        output_config: dict[str, Any] = {}
        if call.effort:
            output_config["effort"] = call.effort
        if call.schema:
            output_config["format"] = {"type": "json_schema", "schema": call.schema}
        req: dict[str, Any] = {
            "model": call.model,
            "max_tokens": call.max_tokens,
            "system": [{"type": "text", "text": call.system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": call.user}],
        }
        if output_config:
            req["output_config"] = output_config
        return req

    async def complete(self, call: ProviderCall) -> ProviderReply:
        req = self._request(call)
        try:
            if self.provider.options.get("server_side_fallback", True):
                async with self._client.beta.messages.stream(**req, betas=[FALLBACK_BETA], fallbacks="default") as stream:
                    message = await stream.get_final_message()
            else:
                async with self._client.messages.stream(**req) as stream:
                    message = await stream.get_final_message()
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            raise CredentialMissing(f"anthropic rejected the key ({exc.status_code})") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderUnavailable(f"anthropic rate limited: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderUnavailable(f"anthropic connection error: {exc}") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:
                raise ProviderUnavailable(f"anthropic server error {exc.status_code}") from exc
            raise LLMError(f"anthropic error {exc.status_code}: {exc.message}") from exc

        text = "".join(block.text for block in message.content if getattr(block, "type", None) == "text")
        usage = message.usage
        return ProviderReply(
            text=text,
            usage=Usage(
                input_tokens=usage.input_tokens or 0,
                output_tokens=usage.output_tokens or 0,
                cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
                cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
            ),
            stop_reason=_STOP.get(message.stop_reason, "other"),
            model=message.model,
            request_id=getattr(message, "_request_id", None),
            raw_stop_reason=message.stop_reason,
        )
