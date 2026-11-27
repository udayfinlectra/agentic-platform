"""Resolve credentials by NAME. Values are never logged, stored or returned in results."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Protocol

from .errors import CredentialMissing


class CredentialResolver(Protocol):
    def get(self, name: str) -> str: ...


class EnvCredentials:
    """Reads keys from environment variables (OS env, or a git-ignored .env loaded by Langflow)."""

    def __init__(self, env: Mapping[str, str] | None = None):
        self._env = env

    def get(self, name: str) -> str:
        env = os.environ if self._env is None else self._env
        value = env.get(name, "")
        if not value.strip():
            raise CredentialMissing(f"environment variable {name} is not set")
        return value
