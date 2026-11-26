# ADR-0002: The Langflow canvas is the orchestrator

- **Status:** Proposed (blueprint review)
- **Date:** 2026-11-26

## Context
In the PoC, Langflow showed 13 identical blocks in a line; every decision (retry, stop, stage order) was in `orchestration/pipeline/stages.py`. The user wants GUI-based orchestration.

## Decision
- Langflow 1.13.2 (MIT), installed in the repo's git-ignored `.venv`, runs at `127.0.0.1:7860`.
- Control flow is drawn on the canvas with a small set of custom nodes: Start Run, Claude Agent, Contract Gate, Stage Checks, Retry Router, Budget Gate, Parallel Join, Executor, Stop Run, Run Summary.
- Each stage is a sub-flow reusing one pattern (budget → agent → contract → checks → retry/stop).
- Nodes stay thin: they call `governance` (checks) and `platform_core` (Claude, run store, executor). Nodes pass a run reference; artifacts stay on disk.
- Flows are exported to `flows/*.json` and committed. Git is the source of truth; a flow-lint test guards secrets and structure.

## Consequences
- Retry cycles on the canvas must be proven in a P1 spike. Fallback: the retry loop lives inside the stage sub-flow, master flow stays acyclic.
- Process changes become canvas edits plus an export, reviewable as JSON diffs.
