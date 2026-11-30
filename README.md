# agentic-platform

A governed multi-agent software-development platform, orchestrated visually in **Langflow** and powered by any LLM vendor through a provider-agnostic gateway (**Claude** by default).

You describe a need in plain English. Agents turn it into a validated URS, a spec, a UX design, backend + middleware + UI code, a code review and executed tests, then start the app. Every step is a reusable module; a scheduler runs independent tasks in parallel. A preflight checks prerequisites, intake picks the work type (new, enhancement, bug fix, hot fix, infra, pipeline), a dedicated agent codes, tests and runs the product locally on a convention-named topic branch (`feature/`, `bug_fix/`, `hot_fix/`) and raises a PR to `development`; Terraform and CI/CD agents follow on approval. Project memory is updated after every task, and a person reviews every stage at its own gate (G-URS, G-ARCH, G-PLAN …; blueprint v2, revision 5).

| | |
|---|---|
| Status | Every stage from intake to release is built and tested offline (324 tests, plus 1 live Langflow test that is opt-in); the design phase S1–S5 also ran for real through the GUI (proofs of concept `poc-0001` and `poc-0002`). See [docs/implementation-status.md](docs/implementation-status.md) for what is verified and what is still missing. |
| Orchestrator | Langflow 1.13.2 (MIT), GUI-first |
| LLM | Any vendor through the gateway; Claude (`claude-opus-5-5`) by default. Switch vendor or key in `config/llm.yaml` / `.env`, never in flows. |
| Predecessor | [udayfinlectra/Agentic-dev](https://github.com/udayfinlectra/Agentic-dev) (Langflow shell + Python pipeline + Gemini) |

## Start here

Everything runs on this machine. Commands are for PowerShell from `D:\GIT\agentic-platform`. The
[user manual](docs/user-manual.md) explains each step, every choice in the GUI and what to do when something goes wrong.

**0. Python and the platform packages (once, on a new machine).** Python 3.13 and the `.venv` every command below uses:

```powershell
winget install --id Python.Python.3.13 --exact
```

```powershell
py -3.13 -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**1. Settings (once).** Copy the template and fill in `ANTHROPIC_API_KEY` and `LANGFLOW_SUPERUSER_PASSWORD`. `.env` is git-ignored; the platform commands and Langflow both read it. Langflow auto-login is off on purpose (`LANGFLOW_AUTO_LOGIN=False`), so you sign in with `LANGFLOW_SUPERUSER`.

```powershell
Copy-Item .env.example .env; notepad .env
```

**2. Prerequisites (once).** See what is missing for the phases you plan to run (`--phase design|build|delivery|release|all`). `--mode manual` gives the PowerShell steps; `--mode auto` installs what it can (keys, sign-ins and administrator steps such as Docker Desktop stay manual):

```powershell
.\.venv\Scripts\python.exe -m platform_core.prereqs --mode check --phase all
```

```powershell
.\.venv\Scripts\python.exe -m platform_core.prereqs --mode manual --phase all
```

**3. Tools (once).** Scanners and checkers used by the delivery and release stages (re-runnable; `-Check` only reports):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-tools.ps1
```

**4. Start Langflow** (keep this terminal open; the script sets `PYTHONPATH` so the platform nodes load, and refuses to start a second copy), then open http://127.0.0.1:7860 and sign in with `LANGFLOW_SUPERUSER` / its password:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-langflow.ps1
```

**5. The platform flows** (the GUI pipeline, the bug-fix flow and the task/gate flows) are JSON files in `workflows\langflow`, which Langflow loads by itself every time it starts (`LANGFLOW_LOAD_FLOWS_PATH` and `LANGFLOW_LOAD_FLOWS_OVERWRITE_ON_NAME_MATCH=True` in `.env`). To update a running Langflow without a restart, upload them in a second terminal:

```powershell
.\.venv\Scripts\python.exe -m platform_core.langflow.setup
```

**6. Approval Inbox**, for the build, delivery and release gates, the Stack & skills editor and the tokens and cost side bar, at http://127.0.0.1:7870:

```powershell
.\.venv\Scripts\python.exe -m platform_core.inbox
```

**7. Run the work in the GUI.** In Langflow open **agentic-delivery-pipeline** (or **agentic-bug-fix**), set **Run Settings**, open the **Playground** and type the need; decide at each gate card. For one window with Langflow and a side bar of the run's outputs (diagrams drawn) and its approvals, open the run page in the Approval Inbox (http://127.0.0.1:7870/outputs; **Hide side bar** / **Show side bar**). The flows open locked: click **Unlock flow** on the canvas to change Run Settings. See [docs/user-manual.md](docs/user-manual.md#3-run-the-delivery-pipeline-in-langflow) and [docs/gui-pipeline.md](docs/gui-pipeline.md).

**Or in the terminal.** Design a new product (add `--gates inbox` to use the Inbox):

```powershell
.\.venv\Scripts\python.exe -m platform_core.pipeline --need "Employees request leave; managers approve or reject; HR sees balances" --run-id run-0001
```

Build, deliver, release, enhancements and bug fixes: see [docs/implementation-status.md](docs/implementation-status.md#run-it-end-to-end). Optional check before a release: `.\.venv\Scripts\python.exe -m platform_core.preflight --release` (Terraform 1.9+, Docker in Linux mode, the Docker provider endpoint, the state folder).

## What you can choose

Run Settings in Langflow (and the Approval Inbox → Stack & skills page at G-STACK) offer, from `patterns/stack_options.yaml`:

| Choice | Options |
|---|---|
| Application type | Web, enterprise, desktop (experimental), mobile (experimental), API service only. It decides which groups below are shown: enterprise adds SSO, roles, audit, multi-tenancy and more; desktop adds a UI toolkit and packaging and hides the web UI, cache and runtime; mobile adds a mobile framework. |
| Business domain and compliance | 33 industries (banking, insurance, healthcare, retail, AI aggregator …) and 17 regulations (GDPR, DPDP, HIPAA, PCI DSS, SOC 2, EU AI Act …); they shape the URS and requirements |
| Stack | UI framework, styling, backend, API style, database (incl. local SQLite, CSV, JSON or MessagePack files), cache / queue, sign-in, integrations, extra tests, runtime (incl. light profiles for low-end machines) |
| Auto and Other | Every group (except the application type) starts with **Auto** (the agents decide, or the recommended option) and ends with **Other**, which opens a text box |
| Prerequisites setup | Check only, auto install, or manual PowerShell steps (stage P, before S1) |
| Repository layout | Where the run builds in the target repository: **Auto** (the repository's own `.agentic/layout.yaml`, else detected from its folders, else the default), the platform default (`backend/app/`, `frontend/`, `tests/`) or a modular monorepo (`modules/<m>/src/<m>/`, `apps/api`, `apps/web/features`, e.g. AIMosaic). See [docs/user-manual.md → Repository layout profiles](docs/user-manual.md#39-repository-layout-profiles). |

| Logo and brand | **None** (default), **Auto** (the brand designer makes 4 concepts: SVG logo, mark and favicon, colors, fonts, tagline; you choose one on the run page before G-BRAND) or **Manual** (your own files from a folder, checked). The approved files are committed into the repository's brand folder (`frontend/brand/`, or `apps/web/public/brand/` in the modular monorepo) and the UX and UI agents use them. See [docs/user-manual.md → G-BRAND](docs/user-manual.md#37-g-brand-logo-and-brand). |

Details: [docs/user-manual.md → Run Settings](docs/user-manual.md#32-run-settings).

## Repository layout

What each folder of this repository holds. Folders marked *(not in git)* are created on your machine and ignored by git. (The
folder layout of the *target* repository a run builds into is a different thing: a profile from `patterns/layouts/`, chosen in
Run Settings; see [Repository layout profiles](docs/user-manual.md#39-repository-layout-profiles).)

| Folder / file | What it contains |
|---|---|
| [`platform_core/`](platform_core) | The platform engine in Python. Every stage, the scheduler, the gates and the run records live here; the Langflow nodes and the command line both call it. Details below. |
| [`platform_components/agentic_platform/`](platform_components/agentic_platform) | The custom **Langflow nodes** on the canvas: `run_settings.py` (Run Settings: need, Run ID, work type, repository and its layout, logo and brand, application type, domain, stack, prerequisites mode), `prerequisites.py` (stage P), `stage.py` (one design stage S1–S5, S3b, S3c, S2b, S7b), `phase.py` (Build, Deliver, Release), `gate_outcome.py` (what Request Changes / Rerun / Restart / Stop / Reject do), `run_summary.py`, `llm_agent.py` (one agent call through the LLM gateway). Langflow loads them through `LANGFLOW_COMPONENTS_PATH`. |
| [`workflows/langflow/`](workflows/langflow) | The **Langflow flows as JSON** (`agentic-delivery-pipeline`, `agentic-bug-fix`, `agentic-task`, `agentic-stage-gate`, `agentic-budget-gate`). Generated from `platform_core/langflow/flows.py`; Langflow loads them on every start (`LANGFLOW_LOAD_FLOWS_PATH`). Do not edit by hand: change the code and run `python -m platform_core.langflow.setup --export-only`. |
| [`agents/`](agents) | One folder per **LLM agent** (A00 Planner, A01 URS Author, A02 URS Validator, A03 Requirements, A04 UX, A05 Backend, A06 Middleware, A07 UI, A08 Code Review, A09 Test, A10 DevOps, A11 Intake, A13 Context, A14 Bug Investigator, A18 Architect, A19 Integration, A22 Brand, W5 Infra, W6 CI/CD): `role.md` is the agent's role (its system prompt) and `skills.yaml` lists the skills it may use, pinned to a version. Agents that are plain code (repo setup, integrator, memory keeper, scanners) are in `platform_core/`. |
| [`skills/`](skills) | The **skill catalog** (40 skills such as `urs-writing`, `solution-architecture`, `brand-identity`, `fastapi-backend`, `frontend-ui`, `terraform-authoring`): `SKILL.md` is the instruction text an agent follows, `skill.yaml` its version and output contract. Editable per run (or for all runs) in the Approval Inbox → Stack & skills before G-STACK. |
| [`contracts/`](contracts) | **JSON Schemas** for every structured agent output (intake, URS, requirements, architecture, run plan, UX spec, review findings, …). An output that does not match its schema is rejected before any person sees it. |
| [`governance/`](governance) | The **automated checks** that decide pass or fail (code, not an LLM): URS checks C01–C12, requirements R01–R10, architecture A01–A12, code K01–K12, logo and brand B01–B05 and M01, integration, infrastructure (Terraform), CI/CD, schema contracts, and the git branch-naming rules. |
| [`config/`](config) | Settings in YAML: `llm.yaml` (LLM vendors, models and the author / checker / coder / mechanical profiles), `gates.yaml` (reviewer role and decisions per gate), `orchestration.yaml` (parallel tasks, attempts, budgets per phase), `subagents.yaml` (skill sub-agents and their branches), `delivery.yaml` (deployment profile, Terraform state, tools venv), `git.yaml` (branch names), `prerequisites.yaml` (what each phase needs and how to install it). |
| [`patterns/`](patterns) | `stack.yaml`, the base approved technology stack, and `stack_options.yaml`, every choice offered in Run Settings and at G-STACK (application type, business domain, compliance, UI, backend, database, sign-in, integrations, tests, runtime), with the instructions each choice adds to the skills. `layouts/` holds the repository layout profiles (`python-web-v1`, the default; `modular-monorepo`): where each kind of component, its tests, the packaging files and the documents go in the target repository. |
| [`scripts/`](scripts) | `start-langflow.ps1` (starts Langflow with `.env` and `PYTHONPATH`), `install-tools.ps1` (scanners and checkers), `visual_blueprint.py` (the SVG flow diagrams in `docs/images/visual/`), and the one-off `gen_*.py` generators that first wrote the agents, skills and contracts (their output is committed and edited by hand since). |
| [`tests/`](tests) | The offline test suite (`python -m pytest -q`): every stage, gate, phase, Langflow node and Inbox page against a fake LLM and an in-memory Langflow (`fake_langflow.py`); `test_langflow_flow_files.py` keeps the flow JSON files in step with the code. `tests/live/` holds the opt-in test against a real Langflow. |
| [`docs/`](docs) | Documentation: [`user-manual.md`](docs/user-manual.md) (start here), `gui-pipeline.md`, `platform-services.md`, `implementation-status.md`, `orchestration-core.md`, `llm-gateway.md`, the blueprints (`blueprint.md`, `blueprint-v2-approval-gates.md`), `stages/` (one page per stage group), `decisions/` (architecture decision records, ADR-0001 to ADR-0011), `diagrams/` (Mermaid sources) and `images/` (rendered SVG diagrams), `spikes/` (spike write-ups). |
| [`spikes/`](spikes) | Proof-of-concept code behind early decisions: `langflow_pause_resume/` (Human Input pause and resume in Langflow) and `third_party_integration/` (a mock-first payment integration with its tests). |
| `.env.example` | The settings template: LLM keys by name, Langflow host, port, folders, sign-in and flow loading. Copy it to `.env`. |
| `requirements.txt`, `requirements.lock.txt`, `pyproject.toml` | Python dependencies (the lock file pins exact versions) and the project, pytest and ruff settings. |
| `.gitignore`, `.gitattributes`, `.editorconfig` | What git ignores (`.env`, `.venv`, `.langflow`, `runs`, caches), line endings, editor settings. |
| `.env` *(not in git)* | Your keys and passwords. |
| `.venv/` *(not in git)* | The Python environment with Langflow and the platform packages. |
| `.langflow/` *(not in git)* | Langflow's own database and settings (flows, Playground messages, users). |
| `runs/` *(not in git)* | One folder per run: state, approved artifacts with their hashes, gate decisions, documents (`docs/`), logs, the per-run stack and skill edits (`overrides/`), and for new development without a Repository the generated app (`app/`). `runs/ledger.jsonl` records every LLM call with tokens and cost. |

Inside [`platform_core/`](platform_core):

| Part | What it does |
|---|---|
| `llm/` | The provider-agnostic LLM gateway: adapters for Anthropic, OpenAI-compatible APIs, Gemini and an offline fake; profiles and credentials from `config/llm.yaml` and `.env`; the token and cost ledger. |
| `stages/` | The logic of every stage: `intake.py` (S1), `urs.py` / `run_urs.py` (S2), `requirements.py` (S3), `brand.py` (S3c logo and brand), `architecture.py` (S4), `plan.py` (S5), `build.py` (S6–S10), `delivery.py` (S11–S15), `release.py` (S16–S19), `bugfix.py` (S2b, S7b), `delta.py` (enhancements: only what changed). |
| `langflow/` | The Langflow client (sign-in, flows, background jobs, pending gates, resume), the flow builder `flows.py` (also writes `workflows/langflow/*.json`), the executor and gates that run tasks as Langflow jobs, and `setup.py`. |
| `inbox/` | The Approval Inbox web server on 127.0.0.1:7870: the gate list, the run page (Langflow with the Outputs / Approvals side bar), the Stack & skills editor and the file-based gates the phases wait on. |
| `gui_pipeline.py` | What the Langflow nodes do: run a stage or phase, post progress, outputs, lineage, tokens and cost to the Playground, record gate outcomes. |
| `pipeline.py`, `phases.py` | The command-line equivalents: design (S1–S5) and build / deliver / release / fix. |
| `scheduler.py`, `gates.py`, `runstore.py` | The task scheduler (parallel tasks, retries, budgets), the gate service, and the run store under `runs/<run-id>/`. |
| `overrides.py`, `skills.py` | Per-run stack choices and skill edits (G-STACK), and the skill catalog with its agent-to-skill pins. |
| `layout.py` | Which repository layout profile a run builds into (resolved once at Run Settings and kept with the run); the profile logic itself is `governance/layout.py`. |
| `workspace.py`, `memory.py`, `tools.py` | Repo setup, task worktrees and the integrator (real git); project memory in the target repo (`.agentic/memory/`); the runner for scanners, pytest and Docker. |
| `preflight.py`, `prereqs.py`, `settings.py`, `envfile.py`, `chat_format.py` | Prerequisite checks and setup (stage P), loading the YAML settings and `.env`, and formatting stage output for the Playground. |

## Read first

| Document | What it covers |
|---|---|
| [docs/user-manual.md](docs/user-manual.md) | **Start here:** setup, starting the services, running the pipeline from the Langflow GUI, every Run Settings choice, gate decisions, the Approval Inbox, where to see execution, troubleshooting |
| [docs/implementation-status.md](docs/implementation-status.md) | What runs today, the run commands, what is not verified yet, remaining gaps |
| [docs/gui-pipeline.md](docs/gui-pipeline.md) | The agentic pipeline on the Langflow canvas: nodes, Run Settings choices, stack and skills review, gates, Playground, bug-fix flow |
| [docs/platform-services.md](docs/platform-services.md) | Approval Inbox and Stack & skills editor, project memory, gate/orchestration/sub-agent config, tools, prerequisites setup |
| [docs/orchestration-core.md](docs/orchestration-core.md) | Scheduler, gates, run store, preflight and prerequisites, Langflow wiring |
| [docs/llm-gateway.md](docs/llm-gateway.md) | How to switch LLM vendor or key without touching a flow |
| [docs/blueprint-v2-approval-gates.md](docs/blueprint-v2-approval-gates.md) | **v2 (rev 5):** a review gate per stage, detailed URS / Architecture (A18) / Planner stages, artifact map, parallel orchestration, skill sub-agents, local run and PR flow, Terraform and CI/CD agents, memory, gap review. Detailed SVG flows in `docs/images/visual/` |
| [docs/spikes/third-party-integration.md](docs/spikes/third-party-integration.md) | Spike: third-party API integration built mock-first (contract, resilience, security tests pass) |
| [docs/spikes/langflow-pause-resume.md](docs/spikes/langflow-pause-resume.md) | P1 spike: native Human Input pause/resume, restart durability, parallel runs and branches in Langflow 1.13.2 (all passed) |
| [docs/blueprint.md](docs/blueprint.md) | The blueprint: goals, architecture, agents, flows, Claude usage, governance, build phases, open decisions. All diagrams inline. |
| [docs/poc-crawl.md](docs/poc-crawl.md) | What the Agentic-dev PoC contains, what we keep, what we replace and why |
| [docs/diagrams/](docs/diagrams/) | The same Mermaid diagrams as standalone `.mmd` files |
| [docs/decisions/](docs/decisions/) | Architecture decision records (ADRs) |

## Branches

| Branch | Use |
|---|---|
| `main` | Stable. Receives `development` when the blueprint and later phases are reviewed. |
| `development` | All current work. |
