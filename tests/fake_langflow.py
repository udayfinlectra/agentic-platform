"""In-memory stand-in for the Langflow v1/v2 endpoints the platform uses (httpx.MockTransport).

Task-flow jobs complete with the JSON the `agent` callback returns. Gate-flow jobs (flows whose
nodes include "gate") become SUSPENDED and complete on resume through the chosen branch.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from typing import Any

import httpx


class FakeLangflow:
    def __init__(self, agent: Callable[[dict[str, Any], str], dict[str, Any]] | None = None, fail_tasks: set[str] = frozenset()):
        self.flows: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.starts: list[dict[str, Any]] = []
        self.resumes: list[dict[str, Any]] = []
        self._ids = itertools.count(1)
        self._agent = agent or (lambda tweaks, text: {"agent_id": tweaks["agent_id"], "output": "ok", "provider": "fake",
                                                       "model": "scripted", "cost_usd": 0.01})
        self._fail_tasks = fail_tasks

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/api/v1/auto_login":
            return httpx.Response(200, json={"access_token": "tok"})
        if not request.headers.get("authorization", "").startswith("Bearer "):
            return httpx.Response(401, json={"detail": "unauthorized"})
        if path == "/api/v1/flows/" and method == "GET":
            return httpx.Response(200, json=[{"id": fid, "name": f["name"], "locked": bool(f.get("locked"))}
                                             for fid, f in self.flows.items()])
        if path == "/api/v1/flows/" and method == "POST":
            body = json.loads(request.content)
            fid = f"flow-{next(self._ids)}"
            self.flows[fid] = body
            return httpx.Response(201, json={"id": fid, **body})
        if path.startswith("/api/v1/flows/") and method == "PATCH":
            fid = path.rsplit("/", 1)[-1]
            body = json.loads(request.content)
            if self.flows.get(fid, {}).get("locked") and set(body) != {"locked"}:  # as Langflow: only an unlock gets through
                return httpx.Response(423, json={"detail": "Flow is locked. Unlock it before making changes."})
            self.flows[fid] = {**self.flows.get(fid, {}), **body}
            return httpx.Response(200, json={"id": fid})
        if path == "/api/v2/workflows" and method == "POST":
            return self._start(json.loads(request.content))
        if path == "/api/v2/workflows" and method == "GET":
            job = self.jobs.get(request.url.params["job_id"])
            return httpx.Response(200 if job else 404, json=job["status"] if job else {"detail": "not found"})
        if path == "/api/v2/workflows/pending":
            fid = request.url.params["flow_id"]
            return httpx.Response(200, json=[
                {"job_id": jid, "flow_id": fid, "request_id": f"gate:{jid}", "options": job["options"]}
                for jid, job in self.jobs.items() if job["flow_id"] == fid and job["status"]["status"] == "suspended"])
        if path.endswith("/resume") and method == "POST":
            return self._resume(path.split("/")[-2], json.loads(request.content))
        return httpx.Response(404, json={"detail": f"no route {method} {path}"})

    def _start(self, body: dict[str, Any]) -> httpx.Response:
        flow = self.flows[body["flow_id"]]
        jid = f"job-{next(self._ids)}"
        self.starts.append(body)
        node_ids = {n["id"] for n in flow["data"]["nodes"]}
        if "gate" in node_ids:
            options = [n.removeprefix("out_") for n in node_ids if n.startswith("out_")]
            self.jobs[jid] = {"flow_id": body["flow_id"], "options": options, "input": body["input_value"],
                              "status": {"status": "suspended", "job_id": jid}}
        else:
            tweaks = body["tweaks"]["agent"]
            try:
                task = json.loads(body["input_value"].split("\n\n<review_feedback>")[0]).get("task")
            except ValueError:
                task = None  # stage inputs are tagged text, not JSON
            if task in self._fail_tasks:
                status = {"status": "failed", "job_id": jid, "error": "component error"}
            else:
                text = json.dumps(self._agent(tweaks, body["input_value"]))
                status = {"status": "completed", "job_id": jid, "output": {"reason": "single", "text": text, "source": "out"}}
            self.jobs[jid] = {"flow_id": body["flow_id"], "options": [], "status": status}
        return httpx.Response(202, json={"job_id": jid, "status": "queued"})

    def _resume(self, jid: str, body: dict[str, Any]) -> httpx.Response:
        job = self.jobs[jid]
        action = body["decision"]["action_id"]
        if body["request_id"] != f"gate:{jid}" or action not in job["options"]:
            return httpx.Response(400, json={"detail": "bad decision"})
        self.resumes.append({"job_id": jid, **body})
        job["status"] = {"status": "completed", "job_id": jid,
                         "output": {"reason": "single", "text": job["input"], "source": f"out_{action}"}}
        return httpx.Response(200, json={"job_id": jid, "status": "queued"})
