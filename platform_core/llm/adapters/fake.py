"""Offline, scripted adapter for tests and dry runs. Never touches the network."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from ..errors import ProviderUnavailable
from ..types import ProviderCall, ProviderReply, Usage
from .base import ProviderAdapter

Script = Callable[[ProviderCall], "ProviderReply | dict | str | Exception"]


class FakeAdapter(ProviderAdapter):
    """Replies come from `script` (a callable) or options.replies (a list, consumed in order).

    A reply may be a ProviderReply, a dict (sent as JSON text), a str, or an Exception to raise.
    With no script, it echoes a JSON object that satisfies a trivial schema.
    """

    def __init__(self, provider, api_key=None, client: Any = None, script: Script | None = None):
        super().__init__(provider, api_key, client)
        self._script = script
        self._replies = list(provider.options.get("replies", []))
        self.calls: list[ProviderCall] = []

    async def complete(self, call: ProviderCall) -> ProviderReply:
        self.calls.append(call)
        if self._script is not None:
            reply = self._script(call)
        elif self._replies:
            reply = self._replies.pop(0)
        else:
            reply = {"ok": True}
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, ProviderReply):
            return reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        if text == "__unavailable__":
            raise ProviderUnavailable("fake provider unavailable")
        return ProviderReply(
            text=text,
            usage=Usage(input_tokens=len(call.system + call.user) // 4, output_tokens=len(text) // 4),
            stop_reason="end",
            model=call.model,
        )
