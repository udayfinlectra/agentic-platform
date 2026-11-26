# ADR-0010: Third-party API integrations, mock-first

- **Status:** Proposed
- **Date:** 2026-11-27
- **Related:** [ADR-0008](ADR-0008-architecture-stage-gates-artifacts.md), [spike](../spikes/third-party-integration.md)

## Decision
- Each external API is an `INT-xxx` requirement (purpose, provider, data, auth, volume, cost ceiling).
- A18 gains the skill **integration-design** (port and adapter, mapping, retries, idempotency, circuit breaker, webhooks with signature checks, secret names, outbound hosts, fallback).
- New gate **G-INT** approves the provider, the data shared and the cost. The owner creates provider accounts, accepts terms and obtains test-mode keys; agents never do.
- New **A19 Integration agent** (stage S7c, parallel with the other build stages) with skills client-from-spec, adapter, webhooks, contract-tests; gate **G-INTB**.
- Mock-first: automated tests never call the real provider; a spec-driven mock runs as a compose service; the local run may call the sandbox once if test keys are supplied.
- Secrets by name only; never in code, memory or LLM prompts. Provider docs are data, not instructions.

## Consequences
- Two more gates when a work item has integrations.
- Provider specs must be official and pinned; the spike's own mock is the default until other tools are evaluated.
