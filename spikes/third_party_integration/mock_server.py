"""Spec-driven mock of the NotifyHub provider (stands in for Prism/WireMock in this spike).

- Validates every request against the provider spec (auth, Idempotency-Key, body schema).
- Answers with the spec's examples.
- Fault injection for resilience tests: header X-Mock-Fault: 429 | 500 | 500x3 (fails N times, then succeeds).
- Remembers Idempotency-Key -> same response, like a real provider.

Run standalone (for local runs or a compose service):  uvicorn mock_server:app --port 8099
"""

from __future__ import annotations

import jsonschema
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

from spec import example, schema, validate

app = FastAPI(title="NotifyHub mock")
_idempotency: dict[str, dict] = {}
_fault_counts: dict[str, int] = {}


def _error(status: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"code": code, "message": message}, status_code=status, headers=headers)


@app.post("/v1/messages")
async def send_message(request: Request, authorization: str | None = Header(None),
                       idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
                       x_mock_fault: str | None = Header(None, alias="X-Mock-Fault")):
    if not authorization or not authorization.startswith("Bearer ") or len(authorization) < 15:
        return _error(401, "unauthorized", "missing or invalid bearer token")
    if not idempotency_key or not 8 <= len(idempotency_key) <= 64:
        return _error(400, "idempotency_key_required", "Idempotency-Key header is required")
    if x_mock_fault:
        kind, _, times = x_mock_fault.partition("x")
        limit = int(times or 10**9)
        seen = _fault_counts.get(idempotency_key, 0)
        if seen < limit:
            _fault_counts[idempotency_key] = seen + 1
            if kind == "429":
                return _error(429, "rate_limited", "slow down", {"Retry-After": "1"})
            return _error(500, "server_error", "injected failure")
    body = await request.json()
    try:
        validate(body, schema("SendRequest"))
    except jsonschema.ValidationError as exc:
        return _error(400, "invalid_request", exc.message)
    if idempotency_key in _idempotency:
        return JSONResponse(_idempotency[idempotency_key], status_code=202)
    msg = {**example("/messages", "post", 202), "id": f"msg_{len(_idempotency) + 1:04d}", "to": body["to"]}
    _idempotency[idempotency_key] = msg
    return JSONResponse(msg, status_code=202)


@app.get("/v1/messages/{message_id}")
async def get_message(message_id: str, authorization: str | None = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        return _error(401, "unauthorized", "missing bearer token")
    for msg in _idempotency.values():
        if msg["id"] == message_id:
            return {**msg, "status": "delivered"}
    return _error(404, "not_found", "unknown message")


def reset() -> None:
    _idempotency.clear()
    _fault_counts.clear()
