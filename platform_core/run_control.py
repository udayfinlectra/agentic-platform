"""Stop, resume or start a run fresh at any time: the run page and Approval Inbox buttons, and

    python -m platform_core.run_control stop   --run-id poc-0003 [--by name] [--runs runs]
    python -m platform_core.run_control resume --run-id poc-0003
    python -m platform_core.run_control fresh  --run-id poc-0003

stop    The run stops now. A phase (Build, Deliver, Release, Fix) cancels its running tasks and starts nothing new; a design
        stage stops before it starts; the Langflow job is cancelled when its id is known. Nothing is approved or rejected,
        and finished tasks and approvals are kept.
resume  The flow runs again with the same Run ID in the same Playground session: approved stages pass through, a phase skips
        its finished tasks and approved stage gates, and only what is left runs. Requests left waiting in the Approval Inbox
        by the stopped run are superseded (the resumed run asks again).
fresh   A new run <run-id>-rN starts from S1 with the same need, settings, and stack and skill choices.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .runstore import RunStore

ACTIVE = {"queued", "pending", "running", "in_progress", "suspended", "paused"}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---- the stop flag (read by phases and stage nodes) ---------------------------------------------


def stop_reason(store: RunStore) -> str | None:
    """Why the run must stop now, or None."""
    stop = (store.load_state().get("control") or {}).get("stop")
    return f"stopped by {stop.get('by') or 'a reviewer'} at {stop.get('at', '')}".strip() if stop else None


def stop_requested_for(store: RunStore):
    return lambda: stop_reason(store)


def clear_stop(store: RunStore) -> None:
    control = dict(store.load_state().get("control") or {})
    if control.pop("stop", None) is not None:
        store.update_state(control=control)


def supersede_pending(store: RunStore) -> list[str]:
    """Approval Inbox requests a stopped run left waiting: marked superseded (no longer listed), the resumed run asks again."""
    inbox = store.path / "inbox"
    done = []
    for req in sorted(inbox.glob("*.json")) if inbox.exists() else []:
        if req.name.endswith((".decision.json", ".superseded.json")):
            continue
        if req.with_name(req.stem + ".decision.json").exists() or req.with_name(req.stem + ".superseded.json").exists():
            continue
        req.with_name(req.stem + ".superseded.json").write_text(json.dumps({"superseded_at": _now()}), encoding="utf-8")
        done.append(req.stem)
    return done


# ---- actions --------------------------------------------------------------------------------------


def _open(runs_root: str | Path, run_id: str) -> RunStore:
    if not run_id or "/" in run_id or "\\" in run_id or run_id.startswith("."):
        raise ValueError("bad run id")
    store = RunStore(Path(runs_root), run_id)
    if not (store.path / "state.json").exists():
        raise FileNotFoundError(f"no run {run_id}")
    return store


def _client():
    import os

    from .envfile import load_env
    from .langflow.client import LangflowClient

    load_env()
    return LangflowClient(os.environ.get("LANGFLOW_URL") or f"http://127.0.0.1:{os.environ.get('LANGFLOW_PORT', '7860')}")


async def _job_state(job: str, client) -> str:
    try:
        status = await client.status(job)
    except Exception:  # noqa: BLE001 - unknown job (Langflow restarted since): not running
        return "unknown"
    return str(status.get("status") or status.get("state") or "").lower()


def flow_id_for(runs_root: Path, settings: dict[str, Any], state: dict[str, Any]) -> str:
    """The Langflow flow that runs this run."""
    from .gui_pipeline import FLOW_FOR_KIND, FLOW_IDS_FILE

    if settings.get("flow_id"):
        return settings["flow_id"]
    kind = "bugfix" if state.get("work_type") in ("bug_fix", "hot_fix") else "delivery"
    ids_file = runs_root / FLOW_IDS_FILE
    if ids_file.exists():
        return json.loads(ids_file.read_text(encoding="utf-8")).get(FLOW_FOR_KIND[kind], "")
    return ""


async def stop(runs_root: str | Path, run_id: str, by: str, client=None) -> dict[str, Any]:
    store = _open(runs_root, run_id)
    state = store.load_state()
    store.update_state(control={**(state.get("control") or {}), "stop": {"by": by, "at": _now()}}, status="stopped",
                       reason=f"stopped by {by}")
    job, cancelled = state.get("langflow_job") or "", None
    if job:
        c = client or _client()
        try:
            cancelled = await c.stop_job(job) if await _job_state(job, c) in ACTIVE else None
        finally:
            if client is None:
                await c.aclose()
    store.append_event({"event": "run_stop_requested", "run_id": run_id, "by": by, "job": job, "job_cancelled": cancelled})
    return {"run_id": run_id, "stopped": True, "job": job, "job_cancelled": cancelled}


async def resume(runs_root: str | Path, run_id: str, by: str, client=None) -> dict[str, Any]:
    from .gui_pipeline import start_run

    store = _open(runs_root, run_id)
    state = store.load_state()
    settings = state.get("run_settings") or {}
    if not settings:
        raise ValueError(f"{run_id} has no run settings yet: start it from the Playground")
    c = client or _client()
    try:
        job = state.get("langflow_job") or ""
        if job:
            current = await _job_state(job, c)
            if current in ACTIVE:
                raise ValueError(f"{run_id} is still running (Langflow job {job[:8]}, {current}): stop it first, or decide "
                                 "the gate it waits at")
        clear_stop(store)
        superseded = supersede_pending(store)
        flow_id = flow_id_for(Path(runs_root), settings, state)
        if not flow_id:
            raise ValueError("the run's Langflow flow is not known: run python -m platform_core.langflow.setup once")
        new_job = await start_run({**settings, "need": settings.get("need") or state.get("need", "")}, flow_id, run_id,
                                  client=c)
    finally:
        if client is None:
            await c.aclose()
    store.update_state(langflow_job=new_job, status="executing", reason=f"resumed by {by}")
    store.append_event({"event": "run_resume_requested", "run_id": run_id, "by": by, "job": new_job, "superseded": superseded})
    return {"run_id": run_id, "resumed": True, "job": new_job, "superseded": superseded}


def prepare_fresh(store: RunStore, by: str) -> dict[str, Any]:
    """A new run <run-id>-rN with the old run's need, settings and Stack & skills choices; returns its run settings."""
    from .gui_pipeline import default_repo, next_run_id

    state = store.load_state()
    settings = dict(state.get("run_settings") or {})
    new_id = next_run_id(store)
    repo = settings.get("repo") or ""
    if repo and Path(repo) == Path(default_repo(settings)):  # the old run's own app folder: the new run gets its own
        repo = ""
    new_settings = {**settings, "run_id": new_id, "repo": repo}
    new = RunStore.create(store.path.parent, new_id, need=state.get("need", settings.get("need", "")),
                          work_type=state.get("work_type", settings.get("work_type", "new_development")),
                          topic_branch=state.get("topic_branch", settings.get("topic", "")))
    if (store.path / "overrides").exists():
        shutil.copytree(store.path / "overrides", new.path / "overrides", dirs_exist_ok=True)
    new.update_state(run_settings=new_settings, fresh_from=store.run_id)
    new.append_event({"event": "run_created_fresh", "run_id": new_id, "from": store.run_id, "by": by})
    store.update_state(status="restarted", reason=f"started fresh as {new_id} by {by}")
    return new_settings


async def fresh(runs_root: str | Path, run_id: str, by: str, client=None) -> dict[str, Any]:
    from .gui_pipeline import start_run

    store = _open(runs_root, run_id)
    state = store.load_state()
    if not state.get("run_settings"):
        raise ValueError(f"{run_id} has no run settings yet: start it from the Playground")
    flow_id = flow_id_for(Path(runs_root), state["run_settings"], state)
    if not flow_id:
        raise ValueError("the run's Langflow flow is not known: run python -m platform_core.langflow.setup once")
    new_settings = prepare_fresh(store, by)
    c = client or _client()
    try:
        job = await start_run({**new_settings, "need": new_settings.get("need") or state.get("need", "")}, flow_id,
                              new_settings["run_id"], client=c)
    finally:
        if client is None:
            await c.aclose()
    RunStore(Path(runs_root), new_settings["run_id"]).update_state(langflow_job=job, status="executing")
    return {"run_id": new_settings["run_id"], "from": run_id, "job": job}


ACTIONS = {"stop": stop, "resume": resume, "fresh": fresh}


def main(argv: list[str] | None = None) -> int:
    from .envfile import load_env
    from .gui_pipeline import DEFAULT_RUNS

    parser = argparse.ArgumentParser(description="Stop, resume or start a run fresh")
    parser.add_argument("action", choices=list(ACTIONS))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--runs", default=DEFAULT_RUNS)
    parser.add_argument("--by", default="command line")
    args = parser.parse_args(argv)
    load_env()
    out = asyncio.run(ACTIONS[args.action](args.runs, args.run_id, args.by))
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
