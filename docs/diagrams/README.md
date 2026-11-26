# Diagrams

Standalone copies of the Mermaid diagrams in [../blueprint.md](../blueprint.md), [../blueprint-v2-approval-gates.md](../blueprint-v2-approval-gates.md) (revision 5) (revision 5) (revision 4) and [../poc-crawl.md](../poc-crawl.md). The Markdown files are the source; these are regenerated from them.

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
| [10-master-flow.mmd](10-master-flow.mmd) | Master flow: every stage with its own review gate, bug path, delivery |
| [11-stage-pattern-v2.mmd](11-stage-pattern-v2.mmd) | Stage and task pattern ending at the stage review gate |
| [12-approval-pause-resume.mmd](12-approval-pause-resume.mmd) | Pause at a gate and resume (native Langflow Human Input) |
| [13-run-states-v2.mmd](13-run-states-v2.mmd) | Run lifecycle |
| [14-branch-model.mmd](14-branch-model.mmd) | Git branch model: feature/, bug_fix/, hot_fix/, infra/, cicd/ |
| [15-design-stages.mmd](15-design-stages.mmd) | Design stages in detail: URS, Requirements, Architecture, Plan with checks and gates |
| [16-sub-agent-isolation.mmd](16-sub-agent-isolation.mmd) | Task branches, worktrees, file-scope locks, Integrator |
| [17-task-dag-parallel.mmd](17-task-dag-parallel.mmd) | W2 Feature: parallel stages, one gate per stage |
| [18-scheduler.mmd](18-scheduler.mmd) | Scheduler: ready queue, worker pool, stage gates |
| [19-topic-branch-delivery.mmd](19-topic-branch-delivery.mmd) | Review, test run, package, local run, PR, merge |
| [20-infra-cicd-delivery.mmd](20-infra-cicd-delivery.mmd) | G-DELIVERY, Terraform ∥ GitHub Actions, G-INFRA, G-CICD, G-APPLY |
| [21-skill-subagents.mmd](21-skill-subagents.mmd) | Skill-based sub-agents under a stage agent |
| [22-agent-hierarchy.mmd](22-agent-hierarchy.mmd) | Parent–child agent hierarchy |
| [23-architecture-stage.mmd](23-architecture-stage.mmd) | A18 Architect: sub-agents, checks, G-ARCH, outputs |
| [24-artifact-map.mmd](24-artifact-map.mmd) | Where artifacts live: target repo vs platform run store |
| [25-security-performance.mmd](25-security-performance.mmd) | A20 security and A21 performance testing in parallel, G-SECURITY, G-PERF |
| [26-third-party-integration.mmd](26-third-party-integration.mmd) | Third-party API integration: INT items, G-INT, A19, mock-first tests, G-INTB |
