# ADR-0008: Architecture agent, a review gate after every stage, artifact map

- **Status:** Proposed
- **Date:** 2026-11-27
- **Related:** [ADR-0005](ADR-0005-human-approval-gates.md), [ADR-0007](ADR-0007-modular-parallel-delivery.md)

## Decision
- **A18 Architect** is a new stage agent. Stage S4 Architecture sits between Requirements (G-REQ) and Plan (G-PLAN). Skill sub-agents: solution-architecture, data-modeling, api-design, security-architecture, deployment-architecture. Outputs: `architecture.json`, `docs/architecture/` (overview, diagrams, ADRs), `openapi.yaml`, ERD, compose topology. Reviewed at **G-ARCH**.
- **A0 Planner moves after G-ARCH** and derives tasks and file scopes from the architecture's module boundaries.
- **Every stage that produces an artifact ends at its own review gate**, named after the stage: G-INTAKE, G-URS / G-BUG, G-REQ, G-ARCH, G-PLAN, G-UX, G-BE, G-MW, G-UI, G-TESTS, G-FIX, G-REVIEW, G-TESTRUN, G-PACKAGE, G-LOCAL, G-PR, G-DELIVERY, G-INFRA, G-CICD, G-APPLY. Exception gates E1–E6 are unchanged. The numbered G0–G12 scheme and the gate profiles are retired; nothing is skipped by default.
- **Package (A10) runs before local run**, because local run uses Docker Compose.
- **Artifact map:** human-readable artifacts go to the target repo (`docs/agentic/<work>/`, `docs/architecture/`, code, `infra/`, `.github/workflows/`, `.agentic/memory/`) and are reviewed in the PR; machine artifacts and audit stay in the platform run store.

## Consequences
- About 18 gates for a new project; mitigated by parallel gates, one gate per stage, review packs and a batch view in the Approval Inbox.
- New skills and templates for architecture are needed (P3).
