"""Vendor-neutral errors. Adapters translate their SDK's exceptions into these."""


class LLMError(Exception):
    """Base class for every gateway error."""


class ConfigError(LLMError):
    """config/llm.yaml is invalid, or an agent/profile/provider is unknown."""


class CredentialMissing(LLMError):
    """The environment variable named by a provider's `credential` is not set (or the key was rejected)."""


class ProviderUnavailable(LLMError):
    """Transient: rate limited, overloaded, network error. The gateway tries the profile's fallback."""


class ProviderRefused(LLMError):
    """The model declined the request (safety). The gateway tries the profile's fallback."""


class OutputInvalid(LLMError):
    """The output did not parse or did not match the schema after the allowed retries."""


class OutputTruncated(LLMError):
    """The output hit max_tokens."""
