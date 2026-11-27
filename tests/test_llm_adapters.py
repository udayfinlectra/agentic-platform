"""Each adapter maps a ProviderCall to its vendor SDK correctly and normalises the reply. No network."""

import anthropic
import httpx
import pytest

from platform_core.llm import CredentialMissing, ProviderUnavailable
from platform_core.llm.adapters.anthropic_adapter import FALLBACK_BETA, AnthropicAdapter
from platform_core.llm.adapters.gemini_adapter import GeminiAdapter
from platform_core.llm.adapters.openai_compatible import OpenAICompatibleAdapter
from platform_core.llm.config import ProviderConfig
from platform_core.llm.types import ProviderCall
from tests.llm_helpers import SCHEMA, FakeAnthropicClient, FakeGeminiClient, FakeOpenAIClient

CALL = ProviderCall(model="model-x", system="SYS", user="USER", schema=SCHEMA, max_tokens=2000, effort="high")


# ---- Anthropic -----------------------------------------------------------------------

async def test_anthropic_request_shape():
    client = FakeAnthropicClient()
    reply = await AnthropicAdapter(ProviderConfig("anthropic", "anthropic"), "k", client=client).complete(CALL)
    req = client.requests[0]
    assert req["model"] == "model-x" and req["max_tokens"] == 2000
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert req["output_config"] == {"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}}
    assert req["betas"] == [FALLBACK_BETA] and req["fallbacks"] == "default"
    assert "temperature" not in req and "thinking" not in req
    assert reply.text == '{"title": "t", "items": []}'  # thinking block ignored, text kept
    assert (reply.stop_reason, reply.usage.cache_read_tokens, reply.request_id) == ("end", 100, "req_1")


async def test_anthropic_without_server_fallback_uses_plain_stream():
    client = FakeAnthropicClient()
    cfg = ProviderConfig("anthropic", "anthropic", options={"server_side_fallback": False})
    await AnthropicAdapter(cfg, "k", client=client).complete(CALL)
    assert "betas" not in client.requests[0] and "fallbacks" not in client.requests[0]


async def test_anthropic_refusal_and_truncation_are_normalised():
    for stop, expected in (("refusal", "refusal"), ("max_tokens", "max_tokens")):
        reply = await AnthropicAdapter(ProviderConfig("anthropic", "anthropic"), "k",
                                       client=FakeAnthropicClient(stop=stop)).complete(CALL)
        assert reply.stop_reason == expected


def _status_error(cls, code):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("err", response=httpx.Response(code, request=request), body=None)


@pytest.mark.parametrize("exc,expected", [
    (_status_error(anthropic.RateLimitError, 429), ProviderUnavailable),
    (_status_error(anthropic.InternalServerError, 529), ProviderUnavailable),
    (_status_error(anthropic.AuthenticationError, 401), CredentialMissing),
])
async def test_anthropic_errors_are_translated(exc, expected):
    adapter = AnthropicAdapter(ProviderConfig("anthropic", "anthropic"), "k", client=FakeAnthropicClient(raise_exc=exc))
    with pytest.raises(expected):
        await adapter.complete(CALL)


# ---- OpenAI-compatible ---------------------------------------------------------------

async def test_openai_request_shape():
    client = FakeOpenAIClient()
    reply = await OpenAICompatibleAdapter(ProviderConfig("openai", "openai_compatible"), "k", client=client).complete(CALL)
    req = client.requests[0]
    assert req["messages"][0] == {"role": "system", "content": "SYS"}
    assert req["max_completion_tokens"] == 2000
    assert req["response_format"]["json_schema"] == {"name": "output", "schema": SCHEMA, "strict": True}
    assert "reasoning_effort" not in req
    assert (reply.stop_reason, reply.usage.input_tokens, reply.usage.cache_read_tokens) == ("end", 50, 20)


async def test_openai_compatible_server_options():
    client = FakeOpenAIClient()
    cfg = ProviderConfig("ollama", "openai_compatible", base_url="http://127.0.0.1:11434/v1",
                         options={"max_tokens_param": "max_tokens", "strict_schema": False, "reasoning_effort": True})
    await OpenAICompatibleAdapter(cfg, None, client=client).complete(CALL)
    req = client.requests[0]
    assert req["max_tokens"] == 2000 and "max_completion_tokens" not in req
    assert req["response_format"]["json_schema"]["strict"] is False
    assert req["reasoning_effort"] == "high"


@pytest.mark.parametrize("finish,refusal,expected", [("length", None, "max_tokens"), ("content_filter", None, "refusal"),
                                                     ("stop", "I can't help with that", "refusal")])
async def test_openai_stop_reasons(finish, refusal, expected):
    client = FakeOpenAIClient(finish=finish, refusal=refusal)
    reply = await OpenAICompatibleAdapter(ProviderConfig("openai", "openai_compatible"), "k", client=client).complete(CALL)
    assert reply.stop_reason == expected


# ---- Gemini --------------------------------------------------------------------------

async def test_gemini_request_shape():
    client = FakeGeminiClient()
    reply = await GeminiAdapter(ProviderConfig("gemini", "gemini"), "k", client=client).complete(CALL)
    req = client.requests[0]
    cfg = req["config"]
    assert req["model"] == "model-x" and req["contents"] == "USER"
    assert cfg.system_instruction == "SYS" and cfg.max_output_tokens == 2000
    assert cfg.response_mime_type == "application/json" and cfg.response_json_schema == SCHEMA
    assert (reply.stop_reason, reply.usage.output_tokens) == ("end", 10)


@pytest.mark.parametrize("finish,blocked,expected", [("MAX_TOKENS", None, "max_tokens"), ("SAFETY", None, "refusal"),
                                                     ("STOP", "PROHIBITED_CONTENT", "refusal")])
async def test_gemini_stop_reasons(finish, blocked, expected):
    client = FakeGeminiClient(finish=finish, blocked=blocked)
    reply = await GeminiAdapter(ProviderConfig("gemini", "gemini"), "k", client=client).complete(CALL)
    assert reply.stop_reason == expected
