import pytest

from platform_core.llm import (
    CredentialMissing,
    LLMGateway,
    LLMRequest,
    MemoryLedger,
    OutputInvalid,
    OutputTruncated,
    ProviderRefused,
    ProviderUnavailable,
)
from platform_core.llm.adapters.fake import FakeAdapter
from platform_core.llm.credentials import EnvCredentials
from platform_core.llm.types import ProviderReply, Usage
from tests.llm_helpers import SCHEMA, config

REQ = LLMRequest(agent_id="a01-urs-author", system="You write URS documents.", user="Need: leave app", schema=SCHEMA, run_id="run-1")


def gateway(cfg, *scripts, ledger=None):
    gw = LLMGateway(cfg, credentials=EnvCredentials({}), ledger=ledger)
    for provider, script in zip(("fake", "fake2"), scripts):
        gw.use_adapter(provider, FakeAdapter(cfg.providers[provider], script=script))
    return gw


async def test_routes_agent_to_profile_and_validates_schema():
    ledger = MemoryLedger()
    gw = gateway(config(), lambda call: {"title": "URS", "items": ["URS-001"]}, ledger=ledger)
    result = await gw.run(REQ)
    assert (result.provider, result.model, result.profile) == ("fake", "m-author", "author")
    assert result.data == {"title": "URS", "items": ["URS-001"]}
    assert result.attempts == 1 and not result.fallback_used
    assert result.cost_usd > 0
    entry = ledger.entries[0]
    assert entry["run_id"] == "run-1" and entry["provider"] == "fake" and "system" not in entry


async def test_profile_settings_reach_the_adapter():
    calls = []
    gw = gateway(config(), lambda call: calls.append(call) or {"title": "x", "items": []})
    await gw.run(REQ)
    assert calls[0].model == "m-author" and calls[0].effort == "medium" and calls[0].max_tokens == 1000
    assert calls[0].schema == SCHEMA


async def test_invalid_output_is_retried_once_with_feedback():
    replies = iter(['{"title": 5}', '{"title": "ok", "items": []}'])
    calls = []
    gw = gateway(config(), lambda call: calls.append(call) or next(replies))
    result = await gw.run(REQ)
    assert result.attempts == 2
    assert "<previous_attempt_errors>" in calls[1].user and "schema" in calls[1].user


async def test_invalid_output_twice_raises():
    gw = gateway(config(), lambda call: "not json")
    with pytest.raises(OutputInvalid):
        await gw.run(REQ)


async def test_free_text_when_no_schema():
    gw = gateway(config(), lambda call: "plain answer")
    result = await gw.run(LLMRequest(agent_id="default", system="s", user="u"))
    assert result.text == "plain answer" and result.data is None


async def test_unavailable_provider_falls_back_to_next_profile():
    cfg = config(**{"profiles.author.fallback": "backup"})
    gw = gateway(cfg, lambda call: ProviderUnavailable("rate limited"), lambda call: {"title": "b", "items": []})
    result = await gw.run(REQ)
    assert (result.provider, result.profile, result.fallback_used) == ("fake2", "backup", True)


async def test_refusal_falls_back_too():
    cfg = config(**{"profiles.author.fallback": "backup"})
    refused = ProviderReply(text="", usage=Usage(), stop_reason="refusal", model="m-author")
    gw = gateway(cfg, lambda call: refused, lambda call: {"title": "b", "items": []})
    assert (await gw.run(REQ)).fallback_used


async def test_refusal_without_fallback_raises():
    refused = ProviderReply(text="", usage=Usage(), stop_reason="refusal", model="m-author")
    gw = gateway(config(), lambda call: refused)
    with pytest.raises(ProviderRefused):
        await gw.run(REQ)


async def test_truncated_output_raises():
    truncated = ProviderReply(text='{"title":', usage=Usage(), stop_reason="max_tokens", model="m-author")
    gw = gateway(config(), lambda call: truncated)
    with pytest.raises(OutputTruncated):
        await gw.run(REQ)


async def test_missing_key_is_reported_by_name_not_value():
    cfg = config(**{"profiles.author.provider": "anthropic", "profiles.author.model": "claude-opus-5-5"})
    gw = LLMGateway(cfg, credentials=EnvCredentials({}))
    with pytest.raises(CredentialMissing, match="ANTHROPIC_API_KEY"):
        await gw.run(REQ)


async def test_failed_calls_are_recorded_in_the_ledger():
    ledger = MemoryLedger()
    gw = gateway(config(), lambda call: ProviderUnavailable("down"), ledger=ledger)
    with pytest.raises(ProviderUnavailable):
        await gw.run(REQ)
    assert ledger.entries[0]["error"] == "ProviderUnavailable"
