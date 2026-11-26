# ADR-0004: No human approval gates

- **Status:** Superseded by [ADR-0005](ADR-0005-human-approval-gates.md)
- **Date:** 2026-11-26
- **Carries over:** Agentic-dev ADR-0005

## Decision
- The platform has no human approval steps. Deterministic checks decide every stage: pass, retry with the errors (bounded by `max_attempts`), or stop the run.
- URS open questions do not stop a run; they are recorded as assumptions and listed in the Run Summary.
- A critical code-review finding, failing tests after the retry, or an exceeded budget stops the run.

## Consequences
- A run can finish on assumptions nobody confirmed; the summary always lists them.
- The PoC's G1 gate code is not ported.
