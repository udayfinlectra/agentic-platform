# agentic-platform

A governed multi-agent software-development platform, orchestrated visually in **Langflow** and powered by any LLM vendor through a provider-agnostic gateway (**Claude** by default).

You describe a need in plain English. Agents turn it into a validated URS, a spec, a UX design, backend + middleware + UI code, a code review and executed tests, then start the app. Every step is a reusable module; a scheduler runs independent tasks in parallel. A preflight checks prerequisites, intake picks the work type (new, enhancement, bug fix, hot fix, infra, pipeline), a dedicated agent codes, tests and runs the product locally on a convention-named topic branch (`feature/`, `bug_fix/`, `hot_fix/`) and raises a PR to `development`; Terraform and CI/CD agents follow on approval. Project memory is updated after every task, and a person reviews every stage at its own gate (G-URS, G-ARCH, G-PLAN …; blueprint v2, revision 5).

| | |
|---|---|
| Status | Every stage from intake to release is built and tested offline (270 tests); see [docs/implementation-status.md](docs/implementation-status.md) for what is verified and what is still missing. |
| Orchestrator | Langflow 1.13.2 (MIT), GUI-first |
| LLM | Any vendor through the gateway; Claude (`claude-opus-5-5`) by default. Switch vendor or key in `config/llm.yaml` / `.env`, never in flows. |
| Predecessor | [udayfinlectra/Agentic-dev](https://github.com/udayfinlectra/Agentic-dev) (Langflow shell + Python pipeline + Gemini) |

## Start here

Everything runs on this machine. Commands are for PowerShell from `D:\GIT\agentic-platform`.

**1. Settings (once).** Copy the template and fill in `ANTHROPIC_API_KEY` and `LANGFLOW_SUPERUSER_PASSWORD`. `.env` is git-ignored; the platform commands and Langflow both read it.

```powershell
Copy-Item .env.example .env; notepad .env
```

**2. Tools (once).** Scanners and checkers used by the delivery and release stages (re-runnable):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-tools.ps1
```

**3. Start Langflow** (keep this terminal open; the script sets `PYTHONPATH` so the platform nodes load, and refuses to start a second copy), then open http://127.0.0.1:7860 and sign in with `LANGFLOW_SUPERUSER` / its password:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-langflow.ps1
```

**4. Upload the platform flows** (the GUI pipeline, the bug-fix flow and the task/gate flows; once per Langflow database and after the flows change), in a second terminal:

```powershell
.\.venv\Scripts\python.exe -m platform_core.langflow.setup
```

**GUI pipeline.** In Langflow open **agentic-delivery-pipeline** (or **agentic-bug-fix**), set Run Settings, open the Playground and type the need; approve each gate in the card. See [docs/gui-pipeline.md](docs/gui-pipeline.md).

**5. Check prerequisites.** Everything should pass; Docker Desktop is needed only for the local run, scans and release. Add `--release` before a release to also require the local deployment prerequisites (Terraform 1.9+, Docker in Linux mode, the Docker provider endpoint, the state folder):

```powershell
.\.venv\Scripts\python.exe -m platform_core.preflight
```

To set up what is missing, get the PowerShell steps (`--mode manual`) or let the platform install it (`--mode auto`; keys, sign-ins and administrator steps stay manual). The Langflow Run Settings node has the same choice (*Prerequisites setup*):

```powershell
.\.venv\Scripts\python.exe -m platform_core.prereqs --mode manual --phase all
```

**6. Approval Inbox (optional)**, to answer gates in the browser at http://127.0.0.1:7870 instead of the terminal:

```powershell
.\.venv\Scripts\python.exe -m platform_core.inbox
```

**7. Run the work.** Design a new product (add `--gates inbox` to use the Inbox):

```powershell
.\.venv\Scripts\python.exe -m platform_core.pipeline --need "Employees request leave; managers approve or reject; HR sees balances" --run-id run-0001
```

Build, deliver, release, enhancements and bug fixes: see [docs/implementation-status.md](docs/implementation-status.md#run-it-end-to-end).

## Read first

| Document | What it covers |
|---|---|
| [docs/implementation-status.md](docs/implementation-status.md) | What runs today, the run commands, what is not verified yet, remaining gaps |
| [docs/gui-pipeline.md](docs/gui-pipeline.md) | The agentic pipeline on the Langflow canvas: nodes, gates, rework, bug-fix flow |
| [docs/platform-services.md](docs/platform-services.md) | Approval Inbox, project memory, gate/orchestration/sub-agent config, tools |
| [docs/orchestration-core.md](docs/orchestration-core.md) | Scheduler, gates, run store, preflight, Langflow wiring |
| [docs/llm-gateway.md](docs/llm-gateway.md) | How to switch LLM vendor or key without touching a flow |
| [docs/blueprint-v2-approval-gates.md](docs/blueprint-v2-approval-gates.md) | **v2 (rev 4):** a review gate per stage, detailed URS / Architecture (A18) / Planner stages, artifact map, parallel orchestration, skill sub-agents, local run and PR flow, Terraform and CI/CD agents, memory, gap review. Detailed SVG flows in `docs/images/visual/` |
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
