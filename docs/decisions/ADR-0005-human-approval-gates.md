# ADR-0005: Human approval gates at every stage

- **Status:** Proposed
- **Date:** 2026-11-26
- **Supersedes:** [ADR-0004](ADR-0004-no-human-gates.md)

## Context
ADR-0004 removed every human approval step, so a run could finish on assumptions nobody confirmed. The owner now wants the full agent workflow with approval gates.

## Decision
- Seven stage gates (G1 URS sign-off, G2 Plan & budget, G3 Requirements, G4 UX, G5 Code review disposition, G6 Test & release readiness, G7 Launch) and three exception gates (E1 Budget, E2 Retries exhausted, E3 Security). Details in [blueprint-v2-approval-gates.md](../blueprint-v2-approval-gates.md).
- Automated checks still run first; a person never approves an artifact that failed them.
- URS open questions must be answered at G1. They no longer become silent assumptions.
- A run pauses at a gate (execution ends, state `awaiting_approval`) and resumes through a Resume Run entry and Dispatcher node on the same master flow.
- Approvals are bound to artifact hashes and stored append-only in `runs/<id>/approvals/`.
- Gates are configured in `config/gates.yaml`; nothing is ever auto-approved by timeout. Critical code-review and security findings cannot be waived.

## Consequences
- Runs take as long as reviewers take, and resumed runs may lose the prompt cache.
- New nodes (Approval Gate, Resume Run, Dispatcher, Exception Gate) and an Approval Inbox page are added to the build.
- Phase P1 must prove that a flow can pause and resume across two executions.

## Amended by ADR-0006
Adds G0 Work intake, E4 Prerequisites missing and E5 Merge conflict, and a memory update after every gate decision.
