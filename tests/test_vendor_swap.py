"""The point of the gateway: the same flow node runs on any vendor; only config and keys change."""

import pytest

from platform_core.llm import LLMGateway, LLMRequest, parse_config
from platform_core.llm.adapters.anthropic_adapter import AnthropicAdapter
from platform_core.llm.adapters.gemini_adapter import GeminiAdapter
from platform_core.llm.adapters.openai_compatible import OpenAICompatibleAdapter
from platform_core.llm.credentials import EnvCredentials
from tests.llm_helpers import BASE, SCHEMA, FakeAnthropicClient, FakeGeminiClient, FakeOpenAIClient

ADAPTERS = {
    "anthropic": (AnthropicAdapter, FakeAnthropicClient),
    "openai": (OpenAICompatibleAdapter, FakeOpenAIClient),
    "gemini": (GeminiAdapter, FakeGeminiClient),
}
REQUEST = LLMRequest(agent_id="a01-urs-author", system="You write URS documents.", user="Need: leave app", schema=SCHEMA)


@pytest.mark.parametrize("vendor", ["anthropic", "openai", "gemini"])
async def test_same_request_runs_on_every_vendor_via_env_override(vendor):
    env = {"AGENTIC_LLM_PROFILE_AUTHOR": f"{vendor}:model-{vendor}"}
    cfg = parse_config(BASE, env=env)
    keys = EnvCredentials({"ANTHROPIC_API_KEY": "a", "OPENAI_API_KEY": "o", "GEMINI_API_KEY": "g"})
    gw = LLMGateway(cfg, credentials=keys)
    adapter_cls, client_cls = ADAPTERS[vendor]
    gw.use_adapter(vendor, adapter_cls(cfg.providers[vendor], "key", client=client_cls()))

    result = await gw.run(REQUEST)  # identical request object for every vendor

    assert result.provider == vendor
    assert result.data == {"title": "t", "items": []}
    assert result.agent_id == "a01-urs-author" and result.profile == "author"


async def test_langflow_node_has_no_vendor_and_follows_config(monkeypatch, tmp_path):
    """The LLM Agent node only carries agent_id; switching vendor is an env/config change."""
    import yaml

    from platform_components.agentic_platform import llm_agent
    from platform_core import llm as llm_pkg

    cfg_file = tmp_path / "llm.yaml"
    cfg_file.write_text(yaml.safe_dump(BASE), encoding="utf-8")
    monkeypatch.setenv("AGENTIC_LLM_CONFIG", str(cfg_file))
    monkeypatch.setenv("AGENTIC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(llm_pkg, "_cached", None)

    node_inputs = {name for name in (i.name for i in llm_agent.LLMAgentComponent.inputs)}
    assert node_inputs == {"agent_id", "system_prompt", "user_input", "output_schema", "run_id"}

    async def run_node():
        node = llm_agent.LLMAgentComponent()
        node.set(agent_id="a01-urs-author", system_prompt="sys", user_input="need", output_schema="")
        return (await node.run_agent()).data

    first = await run_node()
    assert first["provider"] == "fake"

    monkeypatch.setenv("AGENTIC_LLM_PROFILE_AUTHOR", "fake2:other-model")  # vendor switch, no flow edit
    second = await run_node()
    assert (second["provider"], second["model"]) == ("fake2", "other-model")
    assert (tmp_path / "runs" / "ledger.jsonl").read_text(encoding="utf-8").count("\n") == 2
