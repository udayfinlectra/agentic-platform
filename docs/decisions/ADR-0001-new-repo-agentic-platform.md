# ADR-0001: New repository `agentic-platform`

- **Status:** Accepted
- **Date:** 2026-11-26

## Context
The Agentic-dev PoC proved the agent chain, contracts and governance checks. Its orchestration lives in Python behind a linear Langflow shell, and it is tied to Gemini. The user asked for a separate repository for the platform, built on Langflow GUI orchestration and the Claude API. (Agentic-dev's own ADR-0001 notes that the original research used the name `agentic-platform`.)

## Decision
- New private repository `github.com/udayfinlectra/agentic-platform`, local clone `D:\GIT\agentic-platform`.
- `main` is stable; all work goes to `development` and is merged to `main` after review.
- Reusable parts of Agentic-dev (contracts, governance, agent files, fixtures) are copied in with history noted in the commit message, not linked as a submodule.

## Consequences
- Agentic-dev stays untouched as the reference PoC (archive decision D5 in the blueprint).
