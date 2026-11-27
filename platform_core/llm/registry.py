"""Map adapter names to classes. New vendors plug in by dotted path; no core change needed."""

from __future__ import annotations

import importlib

from .errors import ConfigError

BUILTIN_ADAPTERS = {
    "anthropic": "platform_core.llm.adapters.anthropic_adapter:AnthropicAdapter",
    "openai": "platform_core.llm.adapters.openai_compatible:OpenAICompatibleAdapter",
    "openai_compatible": "platform_core.llm.adapters.openai_compatible:OpenAICompatibleAdapter",
    "gemini": "platform_core.llm.adapters.gemini_adapter:GeminiAdapter",
    "fake": "platform_core.llm.adapters.fake:FakeAdapter",
}


def load_adapter_class(ref: str):
    target = BUILTIN_ADAPTERS.get(ref, ref)
    module_name, sep, class_name = target.partition(":")
    if not sep:
        raise ConfigError(f"unknown adapter {ref!r}: use a built-in name ({', '.join(BUILTIN_ADAPTERS)}) or 'module:Class'")
    try:
        return getattr(importlib.import_module(module_name), class_name)
    except (ImportError, AttributeError) as exc:
        raise ConfigError(f"cannot load adapter {ref!r}: {exc}") from exc
