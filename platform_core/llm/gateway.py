"""The provider-agnostic LLM gateway.

Callers (Langflow nodes, agents) pass an LLMRequest naming an agent_id. The gateway resolves
agent -> profile -> provider + model + credential from config, calls that vendor's adapter,
validates the output against the schema (retrying once with the errors as feedback), falls
back to the profile's fallback chain when a provider is unavailable or refuses, and records
every call in the ledger. Swapping vendor or key changes config, never callers.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable

import jsonschema

from .config import LLMConfig, ProfileConfig
from .credentials import CredentialResolver, EnvCredentials
from .errors import LLMError, OutputInvalid, OutputTruncated, ProviderRefused, ProviderUnavailable
from .ledger import Ledger, NullLedger
from .registry import load_adapter_class
from .types import LLMRequest, LLMResult, ProviderCall, Usage

AdapterFactory = Callable[[str], object]


class LLMGateway:
    def __init__(
        self,
        config: LLMConfig,
        credentials: CredentialResolver | None = None,
        ledger: Ledger | None = None,
        output_retries: int = 1,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.config = config
        self._credentials = credentials or EnvCredentials()
        self._ledger = ledger or NullLedger()
        self._output_retries = output_retries
        self._clock = clock
        self._adapters: dict[str, object] = {}

    # -- adapters ---------------------------------------------------------------------

    def adapter(self, provider_name: str):
        if provider_name not in self._adapters:
            provider = self.config.providers[provider_name]
            api_key = self._credentials.get(provider.credential) if provider.credential else None
            cls = load_adapter_class(provider.adapter)
            self._adapters[provider_name] = cls(provider, api_key)
        return self._adapters[provider_name]

    def use_adapter(self, provider_name: str, adapter: object) -> None:
        """Inject a ready adapter (tests, or a custom client)."""
        self._adapters[provider_name] = adapter

    # -- public API -------------------------------------------------------------------

    async def run(self, request: LLMRequest) -> LLMResult:
        chain = self.config.fallback_chain(self.config.profile_for(request.agent_id).name)
        last_error: LLMError | None = None
        for index, profile in enumerate(chain):
            try:
                return await self._run_profile(request, profile, fallback_used=index > 0)
            except (ProviderUnavailable, ProviderRefused) as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    # -- internals --------------------------------------------------------------------

    async def _run_profile(self, request: LLMRequest, profile: ProfileConfig, fallback_used: bool) -> LLMResult:
        adapter = self.adapter(profile.provider)
        feedback = request.feedback
        total_usage, total_cost, started = Usage(), 0.0, self._clock()
        attempts = self._output_retries + 1
        for attempt in range(1, attempts + 1):
            call = ProviderCall(
                model=profile.model,
                system=request.system,
                user=request.user if not feedback else f"{request.user}\n\n<previous_attempt_errors>\n{feedback}\n</previous_attempt_errors>",
                schema=request.schema,
                max_tokens=request.max_tokens or profile.max_tokens,
                effort=profile.effort,
                options=profile.options,
            )
            t0 = self._clock()
            try:
                reply = await adapter.complete(call)
            except LLMError as exc:
                self._record(request, profile, attempt, None, 0.0, self._clock() - t0, error=type(exc).__name__)
                raise
            cost = profile.price.cost(reply.usage)
            total_usage, total_cost = total_usage + reply.usage, total_cost + cost
            self._record(request, profile, attempt, reply, cost, self._clock() - t0)

            if reply.stop_reason == "refusal":
                raise ProviderRefused(f"{profile.provider}/{profile.model} declined the request")
            if reply.stop_reason == "max_tokens":
                raise OutputTruncated(f"{profile.provider}/{profile.model} hit max_tokens={call.max_tokens}")

            data = None
            if request.schema is not None:
                try:
                    data = json.loads(reply.text)
                    jsonschema.validate(data, request.schema)
                except (ValueError, jsonschema.ValidationError) as exc:
                    feedback = f"Your output did not match the required JSON schema: {getattr(exc, 'message', exc)}"
                    if attempt == attempts:
                        raise OutputInvalid(feedback) from exc
                    continue

            return LLMResult(
                agent_id=request.agent_id,
                profile=profile.name,
                provider=profile.provider,
                model=reply.model or profile.model,
                text=reply.text,
                data=data,
                usage=total_usage,
                cost_usd=round(total_cost, 6),
                latency_s=round(self._clock() - started, 3),
                attempts=attempt,
                fallback_used=fallback_used,
                request_id=reply.request_id,
            )
        raise OutputInvalid("no attempts made")  # unreachable

    def _record(self, request, profile, attempt, reply, cost, latency, error=None) -> None:
        self._ledger.record(
            run_id=request.run_id,
            agent_id=request.agent_id,
            profile=profile.name,
            provider=profile.provider,
            model=(reply.model if reply else profile.model),
            attempt=attempt,
            usage=(reply.usage if reply else Usage()),
            cost_usd=round(cost, 6),
            latency_s=round(latency, 3),
            stop_reason=(reply.stop_reason if reply else None),
            request_id=(reply.request_id if reply else None),
            error=error,
        )
