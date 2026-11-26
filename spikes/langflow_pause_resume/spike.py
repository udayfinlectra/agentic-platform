"""P1 spike driver: pause/resume, durability across restart, and parallelism in Langflow 1.13.2.

Usage (Langflow running on 127.0.0.1:7860 with LANGFLOW_AUTO_LOGIN=true):
  python spike.py setup                 create the three spike flows, save ids to state.json
  python spike.py gates N               start N gate runs in background, list pending, resume each with a different decision
  python spike.py pause                 start one gate run and leave it paused (for the restart test)
  python spike.py resume <decision>     resume the run left by `pause` (after restarting Langflow)
  python spike.py concurrency N         start N slow runs (5 s each) at once, report wall-clock time
  python spike.py fanout                one run with two parallel 5 s branches, report wall-clock time
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx

from flows import fanout_flow, gate_flow, slow_flow

BASE = "http://127.0.0.1:7860"
STATE = Path(__file__).with_name("state.json")
TERMINAL = {"completed", "failed", "error", "cancelled", "timed_out", "stopped"}


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, indent=2))


async def client() -> httpx.AsyncClient:
    c = httpx.AsyncClient(base_url=BASE, timeout=60)
    r = await c.get("/api/v1/auto_login")
    r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return c


async def create_flow(c: httpx.AsyncClient, dump: dict) -> str:
    r = await c.post("/api/v1/flows/", json={"name": dump["name"], "description": dump.get("description", ""), "data": dump["data"]})
    if r.status_code >= 400:
        print("create flow failed", r.status_code, r.text[:2000])
        r.raise_for_status()
    return r.json()["id"]


async def start(c: httpx.AsyncClient, flow_id: str, text: str, session: str) -> dict:
    r = await c.post("/api/v2/workflows", json={"flow_id": flow_id, "input_value": text, "session_id": session, "mode": "background"})
    if r.status_code >= 400:
        print("start failed", r.status_code, r.text[:2000])
        r.raise_for_status()
    return r.json()


def job_id_of(resp: dict) -> str:
    for k in ("job_id", "id", "run_id"):
        if resp.get(k):
            return str(resp[k])
    raise KeyError(f"no job id in {resp}")


async def status(c: httpx.AsyncClient, job_id: str) -> dict:
    r = await c.get("/api/v2/workflows", params={"job_id": job_id})
    if r.status_code >= 400:
        return {"status": f"http_{r.status_code}", "body": r.text[:500]}
    return r.json()


def status_name(st: dict) -> str:
    return str(st.get("status") or st.get("state") or "").lower()


async def wait_for(c: httpx.AsyncClient, job_id: str, wanted: set[str], timeout: float = 120) -> dict:
    t0 = time.time()
    st: dict = {}
    while time.time() - t0 < timeout:
        st = await status(c, job_id)
        if status_name(st) in wanted | TERMINAL:
            return st
        await asyncio.sleep(0.5)
    return st


async def pending(c: httpx.AsyncClient, flow_id: str) -> list:
    r = await c.get("/api/v2/workflows/pending", params={"flow_id": flow_id})
    if r.status_code >= 400:
        print("pending failed", r.status_code, r.text[:1000])
        return []
    body = r.json()
    return body if isinstance(body, list) else body.get("pending") or body.get("items") or body.get("data") or [body]


async def resume(c: httpx.AsyncClient, job_id: str, request_id: str, action: str) -> dict:
    payload = {"request_id": request_id, "decision": {"action_id": action, "comment": f"spike decision {action}"}}
    r = await c.post(f"/api/v2/workflows/{job_id}/resume", json=payload)
    if r.status_code >= 400:
        print("resume failed", r.status_code, r.text[:2000])
    return {"http": r.status_code, "body": r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text[:500]}


def brief(st: dict) -> str:
    keep = {k: st.get(k) for k in ("status", "state", "job_id", "outputs", "output", "result", "error") if k in st}
    return json.dumps(keep or st, default=str)[:900]


async def cmd_setup() -> None:
    c = await client()
    state = {"gate": await create_flow(c, gate_flow()), "slow": await create_flow(c, slow_flow()), "fanout": await create_flow(c, fanout_flow())}
    save_state(state)
    print("flows:", state)


async def cmd_gates(n: int) -> None:
    c = await client()
    flow = load_state()["gate"]
    jobs = [job_id_of(await start(c, flow, f"artifact {i} for review", f"gate-{i}-{time.time():.0f}")) for i in range(n)]
    print("started:", jobs)
    for j in jobs:
        st = await wait_for(c, j, {"suspended", "paused", "awaiting_input"})
        print(" ", j, "->", status_name(st))
    pend = await pending(c, flow)
    print("pending requests:", json.dumps(pend, default=str)[:1500])
    by_job = {str(p.get("job_id")): p for p in pend if isinstance(p, dict)}
    decisions = ["approve", "request_changes", "reject"]
    for i, j in enumerate(jobs):
        p = by_job.get(j)
        if not p:
            print("  no pending request for", j)
            continue
        action = decisions[i % len(decisions)]
        print("  resume", j, action, "->", (await resume(c, j, p["request_id"], action))["http"])
    for j in jobs:
        st = await wait_for(c, j, set())
        print("final", j, brief(st))


async def cmd_pause() -> None:
    c = await client()
    state = load_state()
    j = job_id_of(await start(c, state["gate"], "artifact paused across restart", f"restart-{time.time():.0f}"))
    st = await wait_for(c, j, {"suspended", "paused", "awaiting_input"})
    pend = [p for p in await pending(c, state["gate"]) if str(p.get("job_id")) == j]
    state["paused_job"] = j
    state["paused_request"] = pend[0]["request_id"] if pend else None
    save_state(state)
    print("paused job", j, status_name(st), "request", state["paused_request"])


async def cmd_resume(action: str) -> None:
    c = await client()
    state = load_state()
    j = state["paused_job"]
    print("status before resume:", status_name(await status(c, j)))
    pend = [p for p in await pending(c, state["gate"]) if str(p.get("job_id")) == j]
    print("still pending after restart:", bool(pend))
    req = pend[0]["request_id"] if pend else state["paused_request"]
    print("resume ->", (await resume(c, j, req, action))["http"])
    print("final", brief(await wait_for(c, j, set())))


async def cmd_concurrency(n: int) -> None:
    c = await client()
    flow = load_state()["slow"]
    t0 = time.time()
    jobs = await asyncio.gather(*[start(c, flow, f"run {i}", f"slow-{i}-{t0:.0f}") for i in range(n)])
    ids = [job_id_of(r) for r in jobs]
    finals = await asyncio.gather(*[wait_for(c, j, set(), timeout=180) for j in ids])
    wall = time.time() - t0
    print(f"{n} runs x 5 s: wall-clock {wall:.1f} s (sequential would be ~{5 * n} s)")
    for f in finals:
        print(" ", status_name(f), brief(f)[:300])


async def cmd_fanout() -> None:
    c = await client()
    flow = load_state()["fanout"]
    t0 = time.time()
    j = job_id_of(await start(c, flow, "fan-out", f"fanout-{t0:.0f}"))
    st = await wait_for(c, j, set(), timeout=120)
    print(f"two parallel 5 s branches: wall-clock {time.time() - t0:.1f} s (sequential ~10 s)")
    print(" ", brief(st))


def main() -> None:
    cmd, *args = sys.argv[1:] or ["help"]
    if cmd == "setup":
        asyncio.run(cmd_setup())
    elif cmd == "gates":
        asyncio.run(cmd_gates(int(args[0]) if args else 3))
    elif cmd == "pause":
        asyncio.run(cmd_pause())
    elif cmd == "resume":
        asyncio.run(cmd_resume(args[0] if args else "approve"))
    elif cmd == "concurrency":
        asyncio.run(cmd_concurrency(int(args[0]) if args else 4))
    elif cmd == "fanout":
        asyncio.run(cmd_fanout())
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
