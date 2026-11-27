# Orchestration core (build phase P1–P2)

The first runnable pieces of the platform, below the Langflow canvas. Everything here is plain Python with tests; no LLM call is needed to run it.

| Module | What it does | Blueprint |
|---|---|---|
| [`platform_core/llm/`](../platform_core/llm) | Provider-agnostic LLM gateway; vendor and key come from config ([guide](llm-gateway.md)) | ADR-0011 |
| [`platform_core/scheduler.py`](../platform_core/scheduler.py) | Runs an approved task DAG: parallel tasks, a gate per stage, rework on "changes", stop on "reject", retries, budget gate E1 | §4, §16 |
| [`platform_core/gates.py`](../platform_core/gates.py) | Gate service interface; scripted gates for tests; recording gates that write append-only approvals bound to artifact hashes | §16 |
| [`platform_core/runstore.py`](../platform_core/runstore.py) | `runs/<run-id>/`: state, hashed artifacts, approvals, event log | §11 |
| [`platform_core/preflight.py`](../platform_core/preflight.py) | Stage P: checks prerequisites in parallel, installs nothing | §5 |
| [`governance/git_naming.py`](../governance/git_naming.py) | Branch names from [`config/git.yaml`](../config/git.yaml): `feature/`, `bug_fix/`, `hot_fix/`, `infra/`, `cicd/`, task and sub-agent branches | §12 |
| [`governance/contracts.py`](../governance/contracts.py) | Contract check (V1) against [`contracts/*.schema.json`](../contracts) | §7 |
| [`platform_components/agentic_platform/llm_agent.py`](../platform_components/agentic_platform/llm_agent.py) | "LLM Agent" Langflow node (agent_id only) | ADR-0011 |

## Scheduler rules (as implemented and tested)

- A task starts when its dependencies are done and, for each dependency in another stage, that stage's gate is approved; up to `max_parallel` tasks run at once.
- When all tasks of a stage are done, its gate opens. It blocks only stages that depend on it: while G-UX waits, backend and middleware continue.
- **approve** → dependants may start · **request_changes** → the stage's tasks rerun with the reviewer's comment as feedback (max `max_change_rounds`, then E2) · **reject** → the run stops and downstream tasks are cancelled.
- A failing task retries (`max_attempts`) with the error as feedback, then fails the run.
- Each task reserves its budget; if the run budget would be exceeded, gate **E1** opens (`raise_budget` with an amount, or `stop`).
- Every event, artifact and gate decision is written to the run store; a decision is refused if an artifact changed after the request.

The executor is pluggable: today tests use an in-process executor; the next step plugs in Langflow background jobs (`POST /api/v2/workflows`) and the native Human Input gate, as proven in the [P1 spike](spikes/langflow-pause-resume.md).

## Run it

```powershell
.\.venv\Scripts\python.exe -m platform_core.preflight --offline
```

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

88 tests: LLM gateway (42), scheduler (13, including real parallel timing and "gate blocks only its dependents"), run store, git naming, preflight with a fake command runner.
