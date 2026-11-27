# Architecture decision records

| ADR | Title | Status |
|---|---|---|
| [ADR-0001](ADR-0001-new-repo-agentic-platform.md) | New repository `agentic-platform`, separate from the Agentic-dev PoC | Accepted |
| [ADR-0002](ADR-0002-langflow-canvas-is-the-orchestrator.md) | The Langflow canvas is the orchestrator | Proposed, refined by ADR-0007 |
| [ADR-0003](ADR-0003-claude-api.md) | Claude API as the only LLM provider | Refined by ADR-0011 (Claude default, any vendor via config) |
| [ADR-0004](ADR-0004-no-human-gates.md) | No human approval gates; code checks decide | Superseded by ADR-0005 |
| [ADR-0005](ADR-0005-human-approval-gates.md) | Human approval gates at every stage (gate names and a gate per stage: ADR-0008) | Proposed |
| [ADR-0006](ADR-0006-work-types-git-memory.md) | Preflight, work-type agents, git naming conventions, project memory | Proposed |
| [ADR-0007](ADR-0007-modular-parallel-delivery.md) | Modular parallel orchestration, local execution, PR flow, Terraform and CI/CD agents, skill catalog | Proposed |
| [ADR-0008](ADR-0008-architecture-stage-gates-artifacts.md) | Architecture agent A18, a review gate after every stage, artifact map | Proposed |
| [ADR-0009](ADR-0009-security-performance-testing.md) | Security (A20) and performance (A21) testing stages with G-SECURITY and G-PERF | Proposed |
| [ADR-0010](ADR-0010-third-party-integrations.md) | Third-party API integrations, mock-first: INT requirements, G-INT, A19, G-INTB | Proposed |
| [ADR-0011](ADR-0011-provider-agnostic-llm-gateway.md) | Provider-agnostic LLM gateway: switch vendor or key in config, never in flows | Accepted |
