"""Load and validate config/llm.yaml: agent -> profile -> provider + model + credential name."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from .errors import ConfigError
from .types import Usage

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "llm.yaml"
OVERRIDE_PREFIX = "AGENTIC_LLM_PROFILE_"


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    adapter: str  # built-in adapter name or "package.module:Class"
    credential: str | None = None  # NAME of the environment variable holding the key, never the key
    base_url: str | None = None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: float = 0.0
    output: float = 0.0
    cache_read: float = 0.0
    cache_write: float = 0.0

    def cost(self, usage: Usage) -> float:
        return (
            usage.input_tokens * self.input
            + usage.output_tokens * self.output
            + usage.cache_read_tokens * self.cache_read
            + usage.cache_write_tokens * self.cache_write
        ) / 1_000_000


@dataclass(frozen=True)
class ProfileConfig:
    name: str
    provider: str
    model: str
    max_tokens: int = 16000
    effort: str | None = None
    price: Price = field(default_factory=Price)
    fallback: str | None = None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LLMConfig:
    providers: dict[str, ProviderConfig]
    profiles: dict[str, ProfileConfig]
    agents: dict[str, str]
    source: str = "<memory>"

    def profile_for(self, agent_id: str) -> ProfileConfig:
        name = self.agents.get(agent_id) or self.agents.get("default")
        if not name:
            raise ConfigError(f"agent {agent_id!r} has no profile and there is no 'default' agent mapping")
        return self.profiles[name]

    def fallback_chain(self, profile_name: str) -> list[ProfileConfig]:
        chain, seen, name = [], set(), profile_name
        while name:
            if name in seen:
                raise ConfigError(f"fallback cycle at profile {name!r}")
            seen.add(name)
            prof = self.profiles[name]
            chain.append(prof)
            name = prof.fallback
        return chain


def _profile(name: str, raw: Mapping[str, Any]) -> ProfileConfig:
    try:
        return ProfileConfig(
            name=name,
            provider=raw["provider"],
            model=str(raw["model"]),
            max_tokens=int(raw.get("max_tokens", 16000)),
            effort=raw.get("effort"),
            price=Price(**(raw.get("price") or {})),
            fallback=raw.get("fallback"),
            options=dict(raw.get("options") or {}),
        )
    except (KeyError, TypeError) as exc:
        raise ConfigError(f"profile {name!r} is invalid: {exc}") from exc


def parse_config(data: Mapping[str, Any], env: Mapping[str, str] | None = None, source: str = "<memory>") -> LLMConfig:
    env = os.environ if env is None else env
    providers = {
        name: ProviderConfig(
            name=name,
            adapter=str((raw or {}).get("adapter", name)),
            credential=(raw or {}).get("credential"),
            base_url=(raw or {}).get("base_url"),
            options=dict((raw or {}).get("options") or {}),
        )
        for name, raw in (data.get("providers") or {}).items()
    }
    profiles = {name: _profile(name, raw or {}) for name, raw in (data.get("profiles") or {}).items()}
    agents = {str(k): str(v) for k, v in (data.get("agents") or {}).items()}

    # Environment overrides: AGENTIC_LLM_PROFILE_<PROFILE>=<provider>:<model>
    for key, value in env.items():
        if not key.startswith(OVERRIDE_PREFIX) or not value:
            continue
        name = key[len(OVERRIDE_PREFIX):].lower().replace("_", "-")
        if name not in profiles:
            raise ConfigError(f"{key} overrides unknown profile {name!r}")
        provider, sep, model = value.partition(":")
        if not sep or not provider or not model:
            raise ConfigError(f"{key} must look like '<provider>:<model>', got {value!r}")
        profiles[name] = replace(profiles[name], provider=provider, model=model)

    if not providers or not profiles:
        raise ConfigError(f"{source}: 'providers' and 'profiles' are required")
    for prof in profiles.values():
        if prof.provider not in providers:
            raise ConfigError(f"profile {prof.name!r} uses unknown provider {prof.provider!r}")
        if prof.fallback and prof.fallback not in profiles:
            raise ConfigError(f"profile {prof.name!r} falls back to unknown profile {prof.fallback!r}")
    for agent, prof_name in agents.items():
        if prof_name not in profiles:
            raise ConfigError(f"agent {agent!r} uses unknown profile {prof_name!r}")

    cfg = LLMConfig(providers=providers, profiles=profiles, agents=agents, source=source)
    for name in profiles:
        cfg.fallback_chain(name)  # raises on cycles
    return cfg


def load_config(path: str | os.PathLike[str] | None = None, env: Mapping[str, str] | None = None) -> LLMConfig:
    env = os.environ if env is None else env
    path = Path(path or env.get("AGENTIC_LLM_CONFIG") or DEFAULT_PATH)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError as exc:
        raise ConfigError(f"LLM config not found: {path}") from exc
    return parse_config(data, env=env, source=str(path))
