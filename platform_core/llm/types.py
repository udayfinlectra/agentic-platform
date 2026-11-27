"""Vendor-neutral request/response types. Nothing here knows about any provider."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

StopReason = Literal["end", "max_tokens", "refusal", "other"]


@dataclass(frozen=True)
class LLMRequest:
    """What an agent asks for. It names an agent, never a vendor or model."""

    agent_id: str
    system: str
    user: str
    schema: dict[str, Any] | None = None  # JSON Schema of the expected output; None = free text
    max_tokens: int | None = None  # overrides the profile's max_tokens
    run_id: str | None = None
    feedback: str | None = None  # errors from a previous attempt (retry loop)


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


@dataclass(frozen=True)
class ProviderCall:
    """What the gateway hands to an adapter: already resolved to one model."""

    model: str
    system: str
    user: str
    schema: dict[str, Any] | None
    max_tokens: int
    effort: str | None = None  # low | medium | high | xhigh | max; adapters map or ignore
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderReply:
    """What an adapter returns, normalised across vendors."""

    text: str
    usage: Usage
    stop_reason: StopReason
    model: str
    request_id: str | None = None
    raw_stop_reason: str | None = None


@dataclass(frozen=True)
class LLMResult:
    agent_id: str
    profile: str
    provider: str
    model: str
    text: str
    data: Any  # parsed JSON when a schema was given, else None
    usage: Usage
    cost_usd: float
    latency_s: float
    attempts: int
    fallback_used: bool
    request_id: str | None = None
