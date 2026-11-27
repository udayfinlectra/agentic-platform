import pytest

from platform_core.llm import ConfigError, load_config, parse_config
from platform_core.llm.config import Price
from platform_core.llm.types import Usage
from tests.llm_helpers import BASE, config


def test_repo_config_file_is_valid_and_maps_every_agent():
    cfg = load_config(env={})
    assert cfg.profile_for("a18-architect").name == "author"
    assert cfg.profile_for("a08-code-review").name == "checker"
    assert cfg.profile_for("unknown-agent").name == "author"  # falls back to 'default'
    assert {p.provider for p in cfg.profiles.values()} <= set(cfg.providers)


def test_keys_are_referenced_by_name_only():
    cfg = load_config(env={})
    for provider in cfg.providers.values():
        assert provider.credential is None or provider.credential.isupper()


def test_env_override_switches_vendor_without_editing_the_file():
    cfg = parse_config(BASE, env={"AGENTIC_LLM_PROFILE_AUTHOR": "openai:some-model"})
    prof = cfg.profile_for("a01-urs-author")
    assert (prof.provider, prof.model) == ("openai", "some-model")


@pytest.mark.parametrize("value", ["openai", ":model", "openai:"])
def test_bad_override_is_rejected(value):
    with pytest.raises(ConfigError):
        parse_config(BASE, env={"AGENTIC_LLM_PROFILE_AUTHOR": value})


def test_override_of_unknown_profile_is_rejected():
    with pytest.raises(ConfigError):
        parse_config(BASE, env={"AGENTIC_LLM_PROFILE_NOPE": "openai:x"})


def test_unknown_provider_is_rejected():
    with pytest.raises(ConfigError, match="unknown provider"):
        config(**{"profiles.author.provider": "nobody"})


def test_unknown_agent_profile_is_rejected():
    with pytest.raises(ConfigError, match="unknown profile"):
        config(**{"agents.a01-urs-author": "ghost"})


def test_fallback_cycle_is_rejected():
    with pytest.raises(ConfigError, match="cycle"):
        config(**{"profiles.author.fallback": "backup", "profiles.backup.fallback": "author"})


def test_fallback_chain_order():
    cfg = config(**{"profiles.author.fallback": "backup"})
    assert [p.name for p in cfg.fallback_chain("author")] == ["author", "backup"]


def test_price_cost():
    price = Price(input=4.0, output=20.0, cache_read=0.2)
    assert price.cost(Usage(1_000_000, 100_000, 500_000)) == pytest.approx(4.0 + 2.0 + 0.1)
