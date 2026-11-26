"""What the generated app would contain: a port (interface), the NotifyHub adapter, and a webhook verifier.

The app depends only on EmailSender; swapping NotifyHub for another provider means a new adapter,
not changes across the codebase (ports and adapters).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import time
import uuid
from dataclasses import dataclass
from typing import Protocol

import httpx


class EmailSender(Protocol):
    async def send(self, to: str, subject: str, text: str, *, idempotency_key: str | None = None) -> str: ...


class IntegrationError(Exception):
    """Raised after retries are exhausted or the circuit is open; the app decides the fallback."""


@dataclass
class CircuitBreaker:
    failure_threshold: int = 3
    reset_after_s: float = 30.0
    failures: int = 0
    opened_at: float | None = None

    def allow(self) -> bool:
        if self.opened_at is None:
            return True
        if time.monotonic() - self.opened_at >= self.reset_after_s:
            self.opened_at, self.failures = None, 0  # half-open: try again
            return True
        return False

    def record(self, ok: bool) -> None:
        if ok:
            self.failures, self.opened_at = 0, None
        else:
            self.failures += 1
            if self.failures >= self.failure_threshold:
                self.opened_at = time.monotonic()


class NotifyHubAdapter:
    """EmailSender implemented against the NotifyHub API.

    Secrets by name only: NOTIFYHUB_API_KEY and NOTIFYHUB_BASE_URL come from the environment
    (.env locally, a secret manager in the cloud). Agents never see the values.
    """

    def __init__(self, client: httpx.AsyncClient | None = None, *, max_attempts: int = 3,
                 timeout_s: float = 5.0, breaker: CircuitBreaker | None = None, sleep=asyncio.sleep):
        self._base = os.environ.get("NOTIFYHUB_BASE_URL", "http://127.0.0.1:8099/v1")
        self._key = os.environ["NOTIFYHUB_API_KEY"]
        self._client = client or httpx.AsyncClient(timeout=timeout_s)
        self._max_attempts = max_attempts
        self._breaker = breaker or CircuitBreaker()
        self._sleep = sleep
        self.extra_headers: dict[str, str] = {}  # spike only: lets tests inject mock faults

    async def send(self, to: str, subject: str, text: str, *, idempotency_key: str | None = None) -> str:
        if not self._breaker.allow():
            raise IntegrationError("notifyhub circuit open")
        key = idempotency_key or uuid.uuid4().hex
        headers = {"Authorization": f"Bearer {self._key}", "Idempotency-Key": key, **self.extra_headers}
        body = {"to": to, "subject": subject, "text": text}
        last = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                resp = await self._client.post(f"{self._base}/messages", json=body, headers=headers)
            except httpx.TransportError as exc:
                last = f"transport error: {exc}"
            else:
                if resp.status_code == 202:
                    self._breaker.record(True)
                    return resp.json()["id"]
                if resp.status_code in (400, 401):
                    self._breaker.record(True)  # our fault, not the provider's: do not trip the breaker
                    raise IntegrationError(f"notifyhub rejected request: {resp.status_code} {resp.json().get('code')}")
                last = f"http {resp.status_code}"
                if resp.status_code == 429:
                    await self._sleep(float(resp.headers.get("Retry-After", "1")))
                    continue
            await self._sleep(min(0.2 * 2 ** (attempt - 1), 2.0))  # backoff for 5xx / transport errors
        self._breaker.record(False)
        raise IntegrationError(f"notifyhub failed after {self._max_attempts} attempts: {last}")


def verify_webhook(body: bytes, signature_hex: str, secret: str | None = None) -> bool:
    """Check the NotifyHub-Signature header (HMAC-SHA256 of the raw body) in constant time."""
    secret = secret if secret is not None else os.environ["NOTIFYHUB_WEBHOOK_SECRET"]
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_hex or "")
