# ADR-0003: Claude API as the only LLM provider

- **Status:** Proposed (blueprint review)
- **Date:** 2026-11-26
- **Replaces:** Agentic-dev ADR-0004 (Gemini for the PoC)

## Decision
- All agents call Claude through the official `anthropic` Python SDK in `platform_core/claude.py`.
- Default model `claude-opus-5-5` for every agent; model and `effort` per agent are set only in `config/models.yaml`.
- Structured outputs: the agent's contract JSON Schema is passed as `output_config.format`; the Contract Gate re-validates.
- Adaptive thinking with explicit `effort`; no `temperature` (rejected by current models).
- Stable system content (role, prompt, contract, patterns) is prompt-cached.
- `stop_reason` is checked before output is used; server-side refusal fallbacks enabled.
- Every call writes tokens, cache hits, USD and latency to the run ledger.
- Key: `ANTHROPIC_API_KEY` as a Langflow Global Variable (Credential) and in git-ignored `.env`. The user will create it later; until then the pipeline is tested with the fake LLM.

## Consequences
- Estimated ~$3 per full run on Opus 5.5 before caching; measured in phase P5 (decision D1 may move authoring agents to Sonnet 5.5).
- Checker independence relies on separate prompts, higher effort and deterministic checks rather than a different vendor model.
