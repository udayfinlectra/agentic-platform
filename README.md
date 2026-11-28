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

Details: [docs/user-manual.md → Run Settings](docs/user-manual.md#32-run-settings).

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
