# agentic-platform

A governed multi-agent software-development platform, orchestrated visually in **Langflow** and powered by any LLM vendor through a provider-agnostic gateway (**Claude** by default).

You describe a need in plain English. Agents turn it into a validated URS, a spec, a UX design, backend + middleware + UI code, a code review and executed tests, then start the app. Every step is a reusable module; a scheduler runs independent tasks in parallel. A preflight checks prerequisites, intake picks the work type (new, enhancement, bug fix, hot fix, infra, pipeline), a dedicated agent codes, tests and runs the product locally on a convention-named topic branch (`feature/`, `bug_fix/`, `hot_fix/`) and raises a PR to `development`; Terraform and CI/CD agents follow on approval. Project memory is updated after every task, and a person reviews every stage at its own gate (G-URS, G-ARCH, G-PLAN …; blueprint v2, revision 5).

| | |
|---|---|
| Status | Blueprint v2 on `development`; first code: LLM gateway, scheduler, run store, gates, preflight, governance ([docs/orchestration-core.md](docs/orchestration-core.md)). |
| Orchestrator | Langflow 1.13.2 (MIT), GUI-first |
| LLM | Any vendor through the gateway; Claude (`claude-opus-5-5`) by default. Switch vendor or key in `config/llm.yaml` / `.env`, never in flows. |
| Predecessor | [udayfinlectra/Agentic-dev](https://github.com/udayfinlectra/Agentic-dev) (Langflow shell + Python pipeline + Gemini) |

## Read first

| Document | What it covers |
|---|---|
| [docs/orchestration-core.md](docs/orchestration-core.md) | What is built so far and how to run it (scheduler, gates, run store, preflight) |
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
