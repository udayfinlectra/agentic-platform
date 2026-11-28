# Langflow flow folder

The platform's flows as Langflow JSON, one file per flow:

| File | Flow |
|---|---|
| `agentic-delivery-pipeline.json` | The GUI pipeline: Run Settings, P Prerequisites, S1 to S5 with their gates, Build, Deliver, G-MERGE, Release, Run Summary |
| `agentic-bug-fix.json` | The bug-fix flow: Run Settings, P Prerequisites, S1, S2b, S7b with their gates, Deliver, Run Summary |
| `agentic-task.json` | One agent task (used by the command-line phases) |
| `agentic-stage-gate.json` | A stage gate: Approve / Request Changes / Reject (command-line phases) |
| `agentic-budget-gate.json` | The budget gate E1: Raise Budget / Stop (command-line phases) |

**Loaded automatically.** `LANGFLOW_LOAD_FLOWS_PATH` in `.env` points here, so Langflow imports these files when it starts.
With `LANGFLOW_LOAD_FLOWS_OVERWRITE_ON_NAME_MATCH=True` (see `.env.example`) a flow of the same name is replaced by its file on
every start; changes saved on the canvas are reset then.

**Generated, not edited by hand.** The flows are built in code (`platform_core/langflow/flows.py` and the nodes in
`platform_components/agentic_platform/`). After changing them, write the files again and commit them:

```powershell
.\.venv\Scripts\python.exe -m platform_core.langflow.setup --export-only
```

Without `--export-only` the same command also uploads the flows into a running Langflow, so no restart is needed.
`tests/test_langflow_flow_files.py` fails when the files are out of date.
