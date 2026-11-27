"""Google Gemini adapter, via the `google-genai` SDK."""

from __future__ import annotations

from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from ..errors import CredentialMissing, LLMError, ProviderUnavailable
from ..types import ProviderCall, ProviderReply, Usage
from .base import ProviderAdapter

_REFUSAL = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT"}


def _finish(name: str | None) -> str:
    if name == "STOP":
        return "end"
    if name == "MAX_TOKENS":
        return "max_tokens"
    if name in _REFUSAL:
        return "refusal"
    return "other"


class GeminiAdapter(ProviderAdapter):
    def __init__(self, provider, api_key, client: Any = None):
        super().__init__(provider, api_key, client)
        self._client = client if client is not None else genai.Client(api_key=api_key)

    def _config(self, call: ProviderCall) -> types.GenerateContentConfig:
        kwargs: dict[str, Any] = {"system_instruction": call.system, "max_output_tokens": call.max_tokens}
        if call.schema:
            kwargs["response_mime_type"] = "application/json"
            kwargs["response_json_schema"] = call.schema
        return types.GenerateContentConfig(**kwargs)

    async def complete(self, call: ProviderCall) -> ProviderReply:
        try:
            resp = await self._client.aio.models.generate_content(model=call.model, contents=call.user, config=self._config(call))
        except genai_errors.APIError as exc:
            code = getattr(exc, "code", 0) or 0
            if code in (401, 403):
                raise CredentialMissing(f"gemini rejected the key ({code})") from exc
            if code == 429 or code >= 500:
                raise ProviderUnavailable(f"gemini unavailable ({code})") from exc
            raise LLMError(f"gemini error {code}: {exc}") from exc

        candidates = getattr(resp, "candidates", None) or []
        finish = candidates[0].finish_reason if candidates else None
        finish_name = getattr(finish, "name", None) or (str(finish) if finish else None)
        blocked = getattr(getattr(resp, "prompt_feedback", None), "block_reason", None)
        stop = "refusal" if blocked else _finish(finish_name)
        meta = getattr(resp, "usage_metadata", None)
        return ProviderReply(
            text=(resp.text or "") if stop != "refusal" else "",
            usage=Usage(
                input_tokens=(getattr(meta, "prompt_token_count", 0) or 0) if meta else 0,
                output_tokens=((getattr(meta, "candidates_token_count", 0) or 0) + (getattr(meta, "thoughts_token_count", 0) or 0)) if meta else 0,
                cache_read_tokens=(getattr(meta, "cached_content_token_count", 0) or 0) if meta else 0,
            ),
            stop_reason=stop,
            model=getattr(resp, "model_version", None) or call.model,
            request_id=getattr(resp, "response_id", None),
            raw_stop_reason=finish_name,
        )
