# Spike P1: pause/resume and parallel execution in Langflow 1.13.2

| | |
|---|---|
| Date | 2026-11-27 |
| Langflow | 1.13.2 (`langflow`, `lfx` 1.13.2), Python 3.13, local `.venv`, backend only on `127.0.0.1:7860` |
| Code | [`spikes/langflow_pause_resume/`](../../spikes/langflow_pause_resume/) (`flows.py` builds the flows in Python with `lfx`, `spike.py` drives the API) |
| Result | **All four questions answered yes.** Gap 10 is closed; D14 decided (hybrid, see below). |

## What was found in Langflow 1.13.2

Langflow 1.13.2 has **native human-in-the-loop (HITL)**, which the blueprint did not assume:

| Piece | Where | What it does |
|---|---|---|
| **Human Input** node | `lfx/components/flow_controls/human_input.py` | Pauses the flow; shows a prompt; each configured decision (e.g. Approve, Request Changes, Reject) is its own output branch; optional timeout + fallback branch |
| Durable suspended jobs | `JobScopedCheckpointStore` + job status `SUSPENDED` (DB-backed) | The paused graph is checkpointed in Langflow's database |
| v2 workflows API | `langflow/api/v2/workflow.py` | `POST /api/v2/workflows` (`mode: background`), `GET /api/v2/workflows?job_id=` (status), `GET /api/v2/workflows/pending?flow_id=` (waiting requests), `POST /api/v2/workflows/{job_id}/resume` (decision), `POST /api/v2/workflows/stop`, `GET /{job_id}/events` |
| Expiry | setting `background_input_deadline_s` | **Default `None`: a suspended run never expires**; paused time does not count against the compute timeout; cleanup never deletes SUSPENDED jobs |
| Decision validation | `is_decision_allowed` | Only the node's allowed decisions are accepted; resume re-checks flow execute permission |

## Tests and results

| # | Question | Test | Result |
|---|---|---|---|
| 1 | Can a run pause for a person and resume down the chosen branch? | `spike.py gates 3`: 3 background runs of ChatInput → Human Input (Approve / Request Changes / Reject) → one Chat Output per branch | **Yes.** All 3 reached `suspended`; all 3 appeared in `/pending` with prompt, options and `request_id`; resumed with `approve`, `request_changes`, `reject`; each completed through exactly the chosen branch (`out_approve`, `out_request_changes`, `out_reject`) |
| 2 | Does a pause survive a server restart? | `spike.py pause`, kill the Langflow process, start Langflow again, `spike.py resume approve` | **Yes.** After restart the job was still `suspended` and still listed in `/pending`; resume returned 200 and the run completed through `out_approve` |
| 3 | Do separate runs execute concurrently? | `spike.py concurrency 4`: 4 background runs of a flow with a 5 s step | **Yes.** Wall-clock 6.3 s (sequential ≈ 20 s); all four steps started within 0.3 s of each other |
| 4 | Do parallel branches inside one run execute concurrently? | `spike.py fanout`: one run, two 5 s steps fed by the same input, joined | **Yes.** Wall-clock 5.2 s (sequential ≈ 10 s); both steps started and ended at the same second |

## Notes and limits

1. **Building flows from code works.** `lfx` components + `Graph.add_component_edge` + `Graph.prepare()` + `Graph.dump()` produce flow JSON that `POST /api/v1/flows/` accepts. One quirk: the Human Input node only rebuilds its branch outputs in the GUI, so code that sets `decisions` must also set the matching outputs (done in `flows.py`).
2. **A pause suspends the whole run** (stated in the Human Input source: a pausing node "would suspend the whole run"). So "a gate blocks only its dependents" holds **across runs/jobs**, not inside one run. Independent tasks that must keep going while a gate waits run as separate jobs.
3. **Not tested yet:** a Human Input inside a sub-flow called by the Run Flow node (does the parent pause?), the optional timeout/fallback branch, and agent tool-approval pauses (`tool_approval.py`).
4. The CLI (`lfx run`) keeps pauses only in memory; durability needs the Langflow server (as used here).

## Consequences for the blueprint

| Blueprint item | Change |
|---|---|
| Approval Gate node | Use the **native Human Input node** for every gate (G0–G12, E1–E6); a thin platform node before it writes the request record (artifact hashes, branch head) |
| Resume Run + Dispatcher | **Not needed.** The Approval Inbox lists `GET /api/v2/workflows/pending` and decides through `POST /api/v2/workflows/{job_id}/resume` |
| D14 (who executes) | **Hybrid, decided:** Langflow executes each module sub-flow and the fixed parallel branches inside it, with gates as Human Input nodes. The Scheduler starts module runs as **background jobs through the v2 API** (proven concurrent) for the dynamic task DAG (variable fan-out from A0), and treats a suspended job as "waiting at a gate" so other jobs keep running |
| Gap 10 | Closed by this spike; follow-up tests listed in note 3 |

## How to repeat

```powershell
$env:LANGFLOW_CONFIG_DIR="D:\GIT\agentic-platform\.langflow"; $env:LANGFLOW_AUTO_LOGIN="true"
.\.venv\Scripts\langflow.exe run --host 127.0.0.1 --port 7860 --backend-only
```

```powershell
cd spikes\langflow_pause_resume; ..\..\.venv\Scripts\python.exe spike.py setup; ..\..\.venv\Scripts\python.exe spike.py gates 3
```
