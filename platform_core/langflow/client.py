"""Async client for the Langflow APIs the platform needs (Langflow 1.13.x).

v1: auto_login (local) or x-api-key, flows (create / update / list)
v2: POST /api/v2/workflows (mode=background), GET status, GET pending, POST resume
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

import httpx

TERMINAL = {"completed", "failed", "error", "cancelled", "timed_out", "stopped"}


class LangflowError(Exception):
    pass


class LangflowClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 http: httpx.AsyncClient | None = None, poll_s: float = 0.5):
        self.base_url = (base_url or os.environ.get("LANGFLOW_URL") or "http://127.0.0.1:7860").rstrip("/")
        self._api_key = api_key if api_key is not None else os.environ.get("LANGFLOW_API_KEY")
        self._http = http or httpx.AsyncClient(base_url=self.base_url, timeout=60)
        self._headers: dict[str, str] | None = None
        self.poll_s = poll_s

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- auth -------------------------------------------------------------------------------

    async def _auth(self) -> dict[str, str]:
        if self._headers is None:
            user, password = os.environ.get("LANGFLOW_SUPERUSER"), os.environ.get("LANGFLOW_SUPERUSER_PASSWORD")
            if self._api_key:
                self._headers = {"x-api-key": self._api_key}
            elif user and password and os.environ.get("LANGFLOW_AUTO_LOGIN", "true").strip().lower() in ("false", "0", "no"):
                # Langflow with auto-login off: sign in as the configured superuser (password only from the environment)
                resp = await self._http.post("/api/v1/login", data={"username": user, "password": password})
                if resp.status_code >= 400:
                    raise LangflowError(f"login as {user} failed: {resp.status_code} (check LANGFLOW_SUPERUSER / _PASSWORD in .env)")
                self._headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
            else:  # local Langflow with LANGFLOW_AUTO_LOGIN=true
                resp = await self._http.get("/api/v1/auto_login")
                self._raise(resp, "auto_login")
                self._headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
        return self._headers

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        resp = await self._http.request(method, url, headers=await self._auth(), **kwargs)
        self._raise(resp, f"{method} {url}")
        return resp

    @staticmethod
    def _raise(resp: httpx.Response, what: str) -> None:
        if resp.status_code >= 400:
            raise LangflowError(f"{what} failed: {resp.status_code} {resp.text[:500]}")

    # -- flows ------------------------------------------------------------------------------

    async def health(self) -> bool:
        try:
            return (await self._http.get("/health")).status_code == 200
        except httpx.HTTPError:
            return False

    async def upsert_flow(self, dump: dict[str, Any]) -> str:
        """Create the flow, or update the existing one with the same name. Returns its id."""
        flows = (await self._request("GET", "/api/v1/flows/", params={"get_all": "true"})).json()
        items = flows if isinstance(flows, list) else flows.get("items", [])
        body = {"name": dump["name"], "description": dump.get("description", ""), "data": dump["data"]}
        if "locked" in dump:  # platform flows open read-only on the canvas
            body["locked"] = dump["locked"]
        existing = next((f for f in items if f.get("name") == dump["name"]), None)
        if existing:
            if existing.get("locked"):  # Langflow refuses changes to a locked flow (423): unlock it; the body locks it again
                await self._request("PATCH", f"/api/v1/flows/{existing['id']}", json={"locked": False})
            await self._request("PATCH", f"/api/v1/flows/{existing['id']}", json=body)
            return str(existing["id"])
        return str((await self._request("POST", "/api/v1/flows/", json=body)).json()["id"])

    # -- workflows (v2) ---------------------------------------------------------------------

    async def start(self, flow_id: str, input_value: str, session_id: str, tweaks: dict[str, Any] | None = None) -> str:
        body = {"flow_id": flow_id, "input_value": input_value, "session_id": session_id, "mode": "background",
                "tweaks": tweaks or {}}
        data = (await self._request("POST", "/api/v2/workflows", json=body)).json()
        for key in ("job_id", "id", "run_id"):
            if data.get(key):
                return str(data[key])
        raise LangflowError(f"no job id in response: {data}")

    async def status(self, job_id: str) -> dict[str, Any]:
        resp = await self._http.get("/api/v2/workflows", params={"job_id": job_id}, headers=await self._auth())
        if resp.status_code == 500:  # Langflow reports a job that failed as HTTP 500 with code JOB_FAILED
            try:
                detail = resp.json().get("detail") or {}
            except ValueError:
                detail = {}
            if isinstance(detail, dict) and detail.get("code") == "JOB_FAILED":
                data = (detail.get("error_detail") or {}).get("data") or {}
                return {"status": "failed", "job_id": job_id, "error": data.get("text") or detail.get("message", ""),
                        "failed_node": data.get("sender_name")}
        self._raise(resp, "GET /api/v2/workflows")
        return resp.json()

    async def pending(self, flow_id: str) -> list[dict[str, Any]]:
        data = (await self._request("GET", "/api/v2/workflows/pending", params={"flow_id": flow_id})).json()
        return data if isinstance(data, list) else data.get("pending") or data.get("items") or []

    async def stop_job(self, job_id: str) -> bool:
        """Cancel a running job: a background workflow job (v2), else a Playground build (v1). True when one accepted it."""
        for path, body in (("/api/v2/workflows/stop", {"job_id": job_id}), (f"/api/v1/build/{job_id}/cancel", None)):
            try:
                await self._request("POST", path, **({"json": body} if body is not None else {}))
                return True
            except LangflowError:
                continue
        return False

    async def resume(self, job_id: str, request_id: str, action_id: str, comment: str = "") -> None:
        await self._request("POST", f"/api/v2/workflows/{job_id}/resume",
                            json={"request_id": request_id, "decision": {"action_id": action_id, "comment": comment}})

    async def wait(self, job_id: str, until: set[str] | frozenset[str] = frozenset(), timeout: float | None = 600) -> dict[str, Any]:
        """Poll until the job reaches one of `until` or a terminal state."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            st = await self.status(job_id)
            state = str(st.get("status") or st.get("state") or "").lower()
            if state in until or state in TERMINAL:
                return st
            if deadline is not None and time.monotonic() > deadline:
                raise LangflowError(f"job {job_id} still {state!r} after {timeout}s")
            await asyncio.sleep(self.poll_s)


def output_of(status: dict[str, Any]) -> tuple[str | None, str]:
    """(source component id, text) of a finished job."""
    out = status.get("output") or {}
    if out.get("text") is not None:
        return out.get("source"), out["text"]
    for comp_id, item in (status.get("outputs") or {}).items():
        if isinstance(item, dict) and item.get("content") is not None:
            return comp_id, str(item["content"])
    return None, ""
