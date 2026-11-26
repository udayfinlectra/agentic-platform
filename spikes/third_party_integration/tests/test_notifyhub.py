"""Contract, resilience and security tests for the NotifyHub integration — all against the mock, never the real provider."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mock_server  # noqa: E402
from app.notifications import CircuitBreaker, IntegrationError, NotifyHubAdapter, verify_webhook  # noqa: E402
from spec import response_schema, schema, validate  # noqa: E402

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    # Test values only: never real keys, never sent to an LLM.
    monkeypatch.setenv("NOTIFYHUB_API_KEY", "test_key_0123456789")
    monkeypatch.setenv("NOTIFYHUB_BASE_URL", "http://mock/v1")
    monkeypatch.setenv("NOTIFYHUB_WEBHOOK_SECRET", "whsec_test")
    mock_server.reset()


class Recorder:
    """httpx transport that sends requests to the in-process mock and keeps them for contract checks."""

    def __init__(self):
        self.inner = httpx.ASGITransport(app=mock_server.app)
        self.calls: list[tuple[httpx.Request, httpx.Response]] = []

    async def handle_async_request(self, request):
        response = await self.inner.handle_async_request(request)
        await response.aread()
        self.calls.append((request, response))
        return response


def make_adapter(**kw):
    rec = Recorder()
    client = httpx.AsyncClient(transport=rec)
    slept: list[float] = []

    async def fake_sleep(s):
        slept.append(s)

    adapter = NotifyHubAdapter(client, sleep=fake_sleep, **kw)
    return adapter, rec, slept


# ---- contract -------------------------------------------------------------------------

async def test_send_request_and_response_match_the_provider_spec():
    adapter, rec, _ = make_adapter()
    msg_id = await adapter.send("employee@example.com", "Leave approved", "Your leave is approved.")
    req, resp = rec.calls[0]
    validate(json.loads(req.content), schema("SendRequest"))
    validate(resp.json(), response_schema("/messages", "post", 202))
    assert req.headers["Authorization"].startswith("Bearer ")
    assert 8 <= len(req.headers["Idempotency-Key"]) <= 64
    assert msg_id.startswith("msg_")


async def test_same_idempotency_key_never_sends_twice():
    adapter, _, _ = make_adapter()
    a = await adapter.send("a@example.com", "s", "t", idempotency_key="leave-req-42")
    b = await adapter.send("a@example.com", "s", "t", idempotency_key="leave-req-42")
    assert a == b


async def test_invalid_email_is_rejected_without_retrying():
    adapter, rec, _ = make_adapter()
    with pytest.raises(IntegrationError, match="400"):
        await adapter.send("not-an-email", "s", "t")
    assert len(rec.calls) == 1


# ---- resilience -----------------------------------------------------------------------

async def test_rate_limit_honours_retry_after_then_succeeds():
    adapter, rec, slept = make_adapter()
    adapter.extra_headers["X-Mock-Fault"] = "429x1"
    assert (await adapter.send("a@example.com", "s", "t")).startswith("msg_")
    assert [c[1].status_code for c in rec.calls] == [429, 202]
    assert slept == [1.0]


async def test_server_errors_retry_with_backoff_then_raise():
    adapter, rec, slept = make_adapter(max_attempts=3)
    adapter.extra_headers["X-Mock-Fault"] = "500"
    with pytest.raises(IntegrationError, match="after 3 attempts"):
        await adapter.send("a@example.com", "s", "t")
    assert [c[1].status_code for c in rec.calls] == [500, 500, 500]
    assert slept == [0.2, 0.4, 0.8]


async def test_circuit_opens_after_repeated_failures_and_stops_calling():
    breaker = CircuitBreaker(failure_threshold=2, reset_after_s=60)
    adapter, rec, _ = make_adapter(max_attempts=1, breaker=breaker)
    adapter.extra_headers["X-Mock-Fault"] = "500"
    for _ in range(2):
        with pytest.raises(IntegrationError):
            await adapter.send("a@example.com", "s", "t")
    calls_before = len(rec.calls)
    with pytest.raises(IntegrationError, match="circuit open"):
        await adapter.send("a@example.com", "s", "t")
    assert len(rec.calls) == calls_before  # provider not called while open


# ---- security -------------------------------------------------------------------------

def test_webhook_signature_accepts_valid_and_rejects_tampered():
    body = json.dumps({"event": "delivered", "message_id": "msg_0001", "occurred_at": "2026-11-27T10:00:00Z"}).encode()
    validate(json.loads(body), schema("DeliveryEvent"))
    good = hmac.new(b"whsec_test", body, hashlib.sha256).hexdigest()
    assert verify_webhook(body, good)
    assert not verify_webhook(body.replace(b"delivered", b"bounced"), good)
    assert not verify_webhook(body, "")


def test_api_key_is_read_from_environment_only(monkeypatch):
    monkeypatch.delenv("NOTIFYHUB_API_KEY")
    with pytest.raises(KeyError):
        NotifyHubAdapter(httpx.AsyncClient())
