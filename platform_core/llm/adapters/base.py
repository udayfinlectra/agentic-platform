"""The adapter contract every vendor implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..config import ProviderConfig
from ..types import ProviderCall, ProviderReply


class ProviderAdapter(ABC):
    """Translate one ProviderCall into one vendor request and normalise the reply.

    Adapters must:
      - send the system prompt, the user content and (if given) the JSON schema;
      - return stop_reason as one of: end | max_tokens | refusal | other;
      - raise ProviderUnavailable for transient failures (rate limit, overload, network),
        CredentialMissing when the key is rejected, and LLMError for anything else.
    """

    def __init__(self, provider: ProviderConfig, api_key: str | None, client: Any = None):
        self.provider = provider
        self._api_key = api_key

    @abstractmethod
    async def complete(self, call: ProviderCall) -> ProviderReply: ...
