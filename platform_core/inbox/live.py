"""The run's Playground messages from Langflow, for the run page's Live tab (it refreshes by itself; the Playground does not
for runs it did not start). Signed in like the platform scripts (.env: LANGFLOW_API_KEY, or the superuser when auto-login is
off, else auto-login); the token is kept between requests."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

import httpx

_lock = threading.Lock()
_headers: dict[str, str] | None = None


def _base() -> str:
    return (os.environ.get("LANGFLOW_URL") or f"http://127.0.0.1:{os.environ.get('LANGFLOW_PORT', '7860')}").rstrip("/")


def _auth(client: httpx.Client, refresh: bool = False) -> dict[str, str]:
    global _headers
    with _lock:
        if _headers and not refresh:
            return _headers
        if os.environ.get("LANGFLOW_API_KEY"):
            _headers = {"x-api-key": os.environ["LANGFLOW_API_KEY"]}
            return _headers
        user, password = os.environ.get("LANGFLOW_SUPERUSER"), os.environ.get("LANGFLOW_SUPERUSER_PASSWORD")
        if user and password and os.environ.get("LANGFLOW_AUTO_LOGIN", "true").strip().lower() in ("false", "0", "no"):
            resp = client.post("/api/v1/login", data={"username": user, "password": password})
        else:
            resp = client.get("/api/v1/auto_login")
        resp.raise_for_status()
        _headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
        return _headers


def run_messages(runs_root: str | Path, run_id: str, limit: int = 300) -> dict[str, Any]:
    """The newest `limit` messages of the run's Playground session (session id = Run ID), oldest first."""
    from platform_core.run_control import flow_id_for
    from platform_core.runstore import RunStore

    state = RunStore(Path(runs_root), run_id).load_state()
    flow = flow_id_for(Path(runs_root), state.get("run_settings") or {}, state)
    if not flow:
        return {"messages": [], "error": "the run's Langflow flow is not known yet"}
    params = {"flow_id": flow, "session_id": run_id, "order_by": "timestamp", "order": "DESC", "limit": limit}
    try:
        with httpx.Client(base_url=_base(), timeout=10) as client:
            resp = client.get("/api/v1/monitor/messages", params=params, headers=_auth(client))
            if resp.status_code in (401, 403):  # token expired: sign in again once
                resp = client.get("/api/v1/monitor/messages", params=params, headers=_auth(client, refresh=True))
            resp.raise_for_status()
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        return {"messages": [], "error": f"Langflow is not reachable or refused: {str(exc)[:160]}"}
    rows = resp.json()
    rows = rows if isinstance(rows, list) else rows.get("items") or []
    out = [{"id": str(m.get("id", "")), "sender": m.get("sender", ""), "sender_name": m.get("sender_name", ""),
            "text": str(m.get("text") or ""), "timestamp": str(m.get("timestamp", ""))} for m in rows]
    return {"messages": list(reversed(out))}
