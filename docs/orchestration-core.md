# Orchestration core (build phase P1–P2)

The first runnable pieces of the platform, below the Langflow canvas. Everything here is plain Python with tests; no LLM call is needed to run it.

| Module | What it does | Blueprint |
|---|---|---|
| [`platform_core/llm/`](../platform_core/llm) | Provider-agnostic LLM gateway; vendor and key come from config ([guide](llm-gateway.md)) | ADR-0011 |
| [`platform_core/scheduler.py`](../platform_core/scheduler.py) | Runs an approved task DAG: parallel tasks, a gate per stage, rework on "changes", stop on "reject", retries, budget gate E1 | §4, §16 |
| [`platform_core/gates.py`](../platform_core/gates.py) | Gate service interface; scripted gates for tests; recording gates that write append-only approvals bound to artifact hashes | §16 |
| [`platform_core/runstore.py`](../platform_core/runstore.py) | `runs/<run-id>/`: state, hashed artifacts, approvals, event log | §11 |
| [`platform_core/preflight.py`](../platform_core/preflight.py) | Stage P: checks prerequisites in parallel, installs nothing | §5 |
| [`platform_core/prereqs.py`](../platform_core/prereqs.py) | Stage P setup from [`config/prerequisites.yaml`](../config/prerequisites.yaml): check, auto install (never keys, accounts or administrator steps) or manual PowerShell steps, per phase; the **P** node of the GUI pipeline ([details](platform-services.md#prerequisites-setup-stage-p-check-auto-manual)) | §5 |
| [`platform_core/overrides.py`](../platform_core/overrides.py) | Per-run choices from [`patterns/stack_options.yaml`](../patterns/stack_options.yaml): application type (which groups apply), domain, compliance, stack, Auto / Other; writes the run's `stack.yaml` and skill notes; S3b / G-STACK (also shows the run's repository layout, read only) | §14 |
| [`governance/layout.py`](../governance/layout.py) | Repository layout profiles from [`patterns/layouts/`](../patterns/layouts) (pure): from a component's `module_path` its tests, UX, migrations, contract tests, import root and package; the application entry and shell; pytest's paths; packaging files; documents and release folders; detection; the architect's prompt block | — |
| [`platform_core/layout.py`](../platform_core/layout.py) | Which layout a run uses, resolved once at Run Settings (`start_run`) and kept in `runs/<id>/overrides/layout.yaml`: the repository's `.agentic/layout.yaml` (`extends:` a profile), else the Run Settings choice, else a detected profile, else `python-web-v1`; `run_layout(store)` (the approved architecture's copy first) and `current_layout()` for the stages | — |
| [`governance/git_naming.py`](../governance/git_naming.py) | Branch names from [`config/git.yaml`](../config/git.yaml): `feature/`, `bug_fix/`, `hot_fix/`, `infra/`, `cicd/`, task and sub-agent branches (a layout's `git.topic`, e.g. `agent/{run_id}`, names the topic branch instead) | §12 |
| [`governance/contracts.py`](../governance/contracts.py) | Contract check (V1) against [`contracts/*.schema.json`](../contracts) | §7 |
| [`platform_core/stages/urs.py`](../platform_core/stages/urs.py) | Stage S2 URS: A1 with three skill sub-agents, checks C01–C12, A2 validator, G-URS answers guard ([details](stages/urs.md)) | §7.1 |
| [`platform_core/stages/requirements.py`](../platform_core/stages/requirements.py) | Stage S3 Requirements: FR/NFR, parallel acceptance-criteria sub-agents, checks R01–R10 with two-way traceability ([details](stages/requirements.md)) | §7.2 |
| [`platform_core/stages/brand.py`](../platform_core/stages/brand.py) | Stage S3c Logo & brand (A22, after G-STACK): None passes through; Auto designs 4 concepts (chosen on the run page); Manual checks the person's files; G-BRAND records `brand_approved`; `publish_brand` commits the files into the layout's `brand_dir` at the start of Build and records `brand_published`; `build_context` gives the UX and UI agents the brand only after that ([details](stages/brand.md)) | — |
| [`governance/brand_checks.py`](../governance/brand_checks.py) | Brand checks, no LLM: B01 contract, B02 safe SVG, B03 SVG size and square mark/favicon, B04 palette and text contrast, B05 four different concepts; M01 the person's files (types, sizes, safe SVG, no hidden files or symlinks, limits) | — |
| [`platform_core/stages/architecture.py`](../platform_core/stages/architecture.py) | Stage S4 Architecture (A18): solution first, then data, API, security, deployment sub-agents in parallel; checks A01–A11; OpenAPI; G-ARCH | §7.3 |
| [`platform_core/stages/plan.py`](../platform_core/stages/plan.py) | Stage S5 Plan (A0): build-phase DAG derived from the architecture, refined by A0; checks P01–P08; G-PLAN | §7.4 |
| [`platform_core/pipeline.py`](../platform_core/pipeline.py) | Design phase S2→S5 as one scheduler run with four gates; `python -m platform_core.pipeline` asks you at each gate in the terminal | §2 |
| [`platform_core/stages/build.py`](../platform_core/stages/build.py) | Build stages S6–S10 on one engine: skill sub-agents, code checks K01–K12/U01, task worktrees, Integrator ([details](stages/build.md)) | §8 |
| [`platform_core/workspace.py`](../platform_core/workspace.py) | A12 Repo Setup, task worktrees, A16 Integrator (real git) | §5.3 |
| [`platform_core/stages/delivery.py`](../platform_core/stages/delivery.py) | Delivery S11–S15: review (scanners + A8), test run (real pytest), package (A10), local run with security and performance, local acceptance, PR ([details](stages/delivery.md)) | §9 |
| [`platform_core/tools.py`](../platform_core/tools.py) | Tool runner: scanners, pytest, docker; secrets stripped; missing tools reported as not_run | §9.1 |
| [`platform_core/skills.py`](../platform_core/skills.py) | Skill catalog: agent roles and skill prompts from files, agent→skill mapping enforced | §14 |
| [`platform_components/agentic_platform/llm_agent.py`](../platform_components/agentic_platform/llm_agent.py) | "LLM Agent" Langflow node (agent_id only) | ADR-0011 |

## Scheduler rules (as implemented and tested)

- A task starts when its dependencies are done and, for each dependency in another stage, that stage's gate is approved; up to `max_parallel` tasks run at once.
- When all tasks of a stage are done, its gate opens. It blocks only stages that depend on it: while G-UX waits, backend and middleware continue.
- **approve** → dependants may start · **request_changes** → the stage's tasks rerun with the reviewer's comment as feedback (max `max_change_rounds`, then E2) · **reject** → the run stops and downstream tasks are cancelled.
- A failing task retries (`max_attempts`) with the error as feedback, then fails the run. An error with `retry = False`
  (`FinalFailure`: the same tests or Docker failure, a critical security finding) fails at once: the same run would fail the same way.
- `gate_options(stage)` may narrow a gate's decisions and add data for the reviewer (Deliver: no approve while tests fail;
  the build tasks a send back would reopen).
- **send_back** → the run ends `sent_back` with the decision in the run state; `phases.deliver_with_send_back` reopens the build
  tasks (`tasks_reopened` event: pending again with feedback, their stage gate asked again) and resets Deliver (`plan_reset`).
- Each task reserves its budget; if the run budget would be exceeded, gate **E1** opens (`raise_budget` with an amount, or `stop`).
  Spent is what the LLM ledger recorded for the run (failed attempts included), not only what finished tasks reported.
- `resume=True` (every phase) rebuilds an earlier run of the same plan from its events: finished tasks and approved stages are
  kept, a stage whose tasks are all done asks its gate again, only unfinished tasks run.
- `stop_requested()` is polled; a stop (or a cancelled run, e.g. its Langflow job stopped) cancels running tasks, so no LLM
  call keeps running and spending.
- Every event, artifact and gate decision is written to the run store; a decision is refused if an artifact changed after the request.

## Repository layouts (where the run builds)

The platform builds into the target repository's own folder structure. A profile in `patterns/layouts/` (schema
`contracts/layout.schema.json`) gives each kind of component a code pattern (`{module}`, `{package}`, `{path}`, `{slug}`,
`{code}` placeholders) and derives the rest from a component's `module_path`; two ship:

- `python-web-v1`, the default and the platform's original layout (`backend/app/`, `frontend/`, `tests/<component>/`, packaging
  at the root, `infra/`, `.github/workflows/`, documents in `docs/`): every path is what it was before layouts;
- `modular-monorepo` (AIMosaic, ADR-0001): `modules/<m>/src/<m>/` with `modules/<m>/tests/{unit,boundary}`, the API app in
  `apps/api/src/api/` (a fixed entry `api.main:app`, `routers/`, `middleware/`), `apps/web/features/<f>/src/`,
  `db/migrations/<m>/`, `infra/docker/api.Dockerfile`, `infra/local/compose.yaml`, `config/env/api/.env.example`, cross-module
  tests in `tests/`, workers in `apps/workers/<w>/src/`; agents never touch `.github/`, the run's documents are not published
  into the repository, project memory is not committed (`memory: false`), the topic branch is `agent/<run-id>`
  (`git.topic`), and a module may not import another module's package (`isolate_modules: true`, check K12).

Both profiles have a `worker` kind and a `brand_dir` (`frontend/brand/`, `apps/web/public/brand/`). `python-web-v1` sets
neither `memory` (true by default), `git` (the topic comes from `config/git.yaml`) nor `isolate_modules`. Every path in a layout,
including a repository's own `.agentic/layout.yaml`, must be relative and stay inside the repository (no absolute paths, drive
letters or `..`).

The run's layout is resolved once when it starts (`platform_core.layout.start_run`, from the Run Settings node; precedence: the
repository's `.agentic/layout.yaml`, the Run Settings choice, detection, the default) and saved in
`runs/<id>/overrides/layout.yaml`; a continuing run keeps it. The architecture stage designs with it and stores a copy
(`arch["layout"]`); later stages read it with `governance.layout.of(arch)`, else `platform_core.layout.run_layout(store)` or
`current_layout()`, and never re-derive paths from fixed strings. Details: [user manual](user-manual.md#39-repository-layout-profiles).

## Running on Langflow ([`platform_core/langflow/`](../platform_core/langflow))

| Piece | What it does |
|---|---|
| `client.py` | Async client for Langflow 1.13: signs in as `LANGFLOW_SUPERUSER` when auto-login is off, otherwise auto-login, or uses `LANGFLOW_API_KEY`; create/update flows, v2 workflows (`POST /api/v2/workflows` background, status, `/pending`, `/{job_id}/resume`) |
| `flows.py` | Builds the flows in code and uploads them: **agentic-task** (Chat Input → LLM Agent → Chat Output), **agentic-stage-gate** (Human Input: Approve / Request Changes / Reject), **agentic-budget-gate** (Raise Budget / Stop), and the GUI pipelines **agentic-delivery-pipeline** and **agentic-bug-fix** ([gui-pipeline.md](gui-pipeline.md)); every flow is locked and built in the shape the editor keeps (`_stable_in_editor`); `export_flows()` writes them to `workflows/langflow/*.json`, which Langflow loads on every start |
| `executor.py` | Scheduler executor: each task is a Langflow background job; `agent_id`, prompts and schema go in as tweaks of the LLM Agent node (never a vendor); the JSON result becomes the task's artifact |
| `gates.py` | Gate service on the native Human Input node: the gate job pauses (SUSPENDED); a person decides in Langflow's Playground card or through `decide()` (Approval Inbox / CLI, with comment); the branch that ran is the decision |
| `setup.py` | `python -m platform_core.langflow.setup` writes the flow files and uploads the flows (`--export-only`: files only); `wire()` returns executor + gates ready for the Scheduler |

**Live result (real Langflow 1.13.2, all profiles on the offline fake vendor):** the 10-task feature plan completed in 13.2 s; all 10 gates (9 stage gates + 1 rework round of G-ARCH) were real SUSPENDED Langflow jobs resumed through the API; up to 4 task jobs ran at once; approvals with artifact hashes landed in the run store.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-langflow.ps1
```

```powershell
.\.venv\Scripts\python.exe -m platform_core.langflow.setup
```

Live test (needs the server above, with `AGENTIC_LLM_PROFILE_AUTHOR/CHECKER/CODER/MECHANICAL=fake:scripted` for a no-cost run):

```powershell
$env:AGENTIC_LIVE_LANGFLOW="1"; .\.venv\Scripts\python.exe -m pytest tests/live -q -s
```

## Run it

```powershell
.\.venv\Scripts\python.exe -m platform_core.preflight --offline
```

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

320 tests (+1 live, skipped by default). When this list was written (267 tests): LLM gateway (42), scheduler (13, including real parallel timing and "gate blocks only its dependents"), Langflow integration against an in-memory Langflow API (7), URS stage (20), Requirements stage (16), Architecture (18), Plan (10), full design phase S2→S5 (2), build S6–S10 and delivery S11–S15 with real git, integration and payments (16), release S16–S19 with Terraform and GitHub Actions checks (38), intake and enhancement deltas (7), bug and hot fix with real pytest (6), sub-agent branches, rebase-and-retest and perf baseline (4), tools, config, memory and Approval Inbox (11), run store, git naming, preflight with a fake command runner.

## Try the design phase

Needs an LLM key in `.env` (costs tokens: roughly $1–3 for one run on the default model, an estimate). It asks you at G-URS, G-REQ, G-ARCH and G-PLAN in the terminal and writes everything under `runs/<run-id>/docs/`.

```powershell
.\.venv\Scripts\python.exe -m platform_core.pipeline --need "Employees request leave; managers approve or reject; HR sees balances" --run-id run-0001
```
