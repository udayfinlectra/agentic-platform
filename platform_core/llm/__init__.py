"""Provider-agnostic LLM gateway (ADR-0011).

    from platform_core.llm import default_gateway, LLMRequest
    result = await default_gateway().run(LLMRequest(agent_id="a01-urs-author", system=..., user=..., schema=...))

Vendor, model and key come from config/llm.yaml and environment variables; callers never name them.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from .config import DEFAULT_PATH, LLMConfig, load_config, parse_config
from .credentials import EnvCredentials
from .errors import (
    ConfigError,
    CredentialMissing,
    LLMError,
    OutputInvalid,
    OutputTruncated,
    ProviderRefused,
    ProviderUnavailable,
)
from .gateway import LLMGateway
from .ledger import JsonlLedger, MemoryLedger, NullLedger
from .types import LLMRequest, LLMResult, Usage

__all__ = [
    "ConfigError", "CredentialMissing", "JsonlLedger", "LLMConfig", "LLMError", "LLMGateway", "LLMRequest",
    "LLMResult", "MemoryLedger", "NullLedger", "OutputInvalid", "OutputTruncated", "ProviderRefused",
    "ProviderUnavailable", "Usage", "default_gateway", "load_config", "parse_config",
]

_lock = threading.Lock()
_cached: tuple[tuple, LLMGateway] | None = None


def default_gateway() -> LLMGateway:
    """Gateway built from config/llm.yaml (or AGENTIC_LLM_CONFIG), rebuilt when the file or overrides change.

    So a vendor or model change in config takes effect on the next call, with no restart and no flow edit.
    A changed key in the environment is picked up when the gateway is rebuilt.
    """
    global _cached
    path = Path(os.environ.get("AGENTIC_LLM_CONFIG") or DEFAULT_PATH)
    overrides = tuple(sorted((k, v) for k, v in os.environ.items() if k.startswith("AGENTIC_LLM_PROFILE_")))
    key = (str(path), path.stat().st_mtime if path.exists() else None, overrides)
    with _lock:
        if _cached is None or _cached[0] != key:
            runs_dir = Path(os.environ.get("AGENTIC_RUNS_DIR", "runs"))
            _cached = (key, LLMGateway(load_config(path), EnvCredentials(), JsonlLedger(runs_dir / "ledger.jsonl")))
        return _cached[1]
