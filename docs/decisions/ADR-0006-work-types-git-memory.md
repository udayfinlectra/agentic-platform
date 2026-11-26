# ADR-0006: Preflight, work-type agents, git conventions and project memory

- **Status:** Proposed
- **Date:** 2026-11-26
- **Related:** [ADR-0005](ADR-0005-human-approval-gates.md)

## Context
The v2 flow assumed every run builds a new app from scratch, in a run folder, with no memory between runs. Real work is mostly enhancements and fixes to existing projects, and several agents may work on the same project at once.

## Decision
- **Preflight (Stage P)** checks every prerequisite before a run starts; failures open gate E4. Nothing is installed automatically.
- **A11 Intake** reads the target repo and its memory and classifies the work as new development, enhancement, bug fix or hot fix; a person confirms at **G0**.
- **One dedicated work-type agent per kind of work:** W1 New Project, W2 Feature, W3 Bug Fix, W4 Hot Fix, each a sub-flow with its own stages and gates.
- **Branch naming:** `feature/initial-setup` (new project), `feature/<name>`, `bug_fix/<name>`, `hot_fix/<name>`; sub-agents use `<work-branch>--<agent-id>`. Feature and bug-fix branches come from `development`; hot fixes come from `main` and the agent raises their PR to `main` only (the back-merge into `development` is manual, see ADR-0007).
- **New projects:** A12 creates `main`, then `development` (default, protected), then `feature/initial-setup`.
- **Project memory** lives in the target repo under `.agentic/memory/`, is read at intake and **updated by A15 Memory Keeper after every stage and every gate decision**, and is reviewed in the same PR as the code.
- **No conflicting changes:** every branch and sub-agent gets its own git worktree, A0 assigns non-overlapping file scopes enforced by a lock registry and stage checks, and A16 Integrator merges sub-branches one at a time; unresolved conflicts open gate E5.

## Consequences
- Generated code now lives in real project repos, not in `runs/<id>/workspace`; the platform needs push rights (checked by Preflight).
- More nodes to build: Preflight, Intake, Repo Setup, Context Reader, Bug Investigator, Memory Keeper, Integrator, and four work-type sub-flows.
- Memory commits add noise to project history; they use the `memory(...)` commit type so they can be filtered.
