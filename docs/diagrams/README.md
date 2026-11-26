# Diagrams

Standalone copies of the Mermaid diagrams in [../blueprint.md](../blueprint.md) and [../poc-crawl.md](../poc-crawl.md). The Markdown files are the source; these are regenerated from them.

| File | Shows |
|---|---|
| [01-system-context.mmd](01-system-context.mmd) | System context: Langflow, packages, Claude API, run store, executor |
| [02-langflow-nodes.mmd](02-langflow-nodes.mmd) | Custom Langflow nodes and how they connect |
| [03-master-flow.mmd](03-master-flow.mmd) | Master flow: need to running app, with retries, parallel A6/A7 and stop |
| [04-stage-pattern.mmd](04-stage-pattern.mmd) | Stage pattern reused by every stage |
| [05-claude-call-sequence.mmd](05-claude-call-sequence.mmd) | One Claude call inside the Claude Agent node |
| [06-trace-chain.mmd](06-trace-chain.mmd) | Traceability chain checked by A8 and A9 |
| [07-run-states.mmd](07-run-states.mmd) | Run lifecycle states |
| [08-build-phases.mmd](08-build-phases.mmd) | Build phases P0 to P6 |
| [09-poc-as-built.mmd](09-poc-as-built.mmd) | How the Agentic-dev PoC is wired today |
