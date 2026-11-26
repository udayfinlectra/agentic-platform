# agentic-platform

A governed multi-agent software-development platform, orchestrated visually in **Langflow** and powered by the **Claude API**.

You describe a need in plain English. Agents turn it into a validated URS, a spec, a UX design, backend + middleware + UI code, a code review and executed tests, then start the app. Every decision (pass, retry, stop, approve) is a node you can see and edit on the Langflow canvas. Code checks run first; then a person approves each stage at gates G1–G7 (blueprint v2).

| | |
|---|---|
| Status | **Blueprint, in review** on branch `development`. No code yet. |
| Orchestrator | Langflow 1.13.2 (MIT), GUI-first |
| LLM | Claude API (`claude-opus-5-5` default). Key `ANTHROPIC_API_KEY` to be added later. |
| Predecessor | [udayfinlectra/Agentic-dev](https://github.com/udayfinlectra/Agentic-dev) (Langflow shell + Python pipeline + Gemini) |

## Read first

| Document | What it covers |
|---|---|
| [docs/blueprint-v2-approval-gates.md](docs/blueprint-v2-approval-gates.md) | **v2:** full workflow with human approval gates G1–G7 and exception gates E1–E3, pause/resume, Approval Inbox, audit trail |
| [docs/blueprint.md](docs/blueprint.md) | The blueprint: goals, architecture, agents, flows, Claude usage, governance, build phases, open decisions. All diagrams inline. |
| [docs/poc-crawl.md](docs/poc-crawl.md) | What the Agentic-dev PoC contains, what we keep, what we replace and why |
| [docs/diagrams/](docs/diagrams/) | The same Mermaid diagrams as standalone `.mmd` files |
| [docs/decisions/](docs/decisions/) | Architecture decision records (ADRs) |

## Branches

| Branch | Use |
|---|---|
| `main` | Stable. Receives `development` when the blueprint and later phases are reviewed. |
| `development` | All current work. |
