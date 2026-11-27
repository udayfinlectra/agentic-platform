# ADR-0011: Provider-agnostic LLM gateway

- **Status:** Accepted (implemented on `feature/llm-gateway-foundation`)
- **Date:** 2026-11-27
- **Refines:** [ADR-0003](ADR-0003-claude-api.md) (Claude stays the default vendor, but not the only one)

## Context
The owner wants to change the LLM vendor or key without editing or updating any flow.

## Decision
- Flows and agents never name a vendor, model or key. A Langflow **LLM Agent** node carries only an `agent_id`.
- `platform_core.llm.LLMGateway` resolves `agent_id → profile → provider + model` from `config/llm.yaml`. Each provider names the **environment variable** that holds its key; keys never appear in config, flows, memory or logs.
- One adapter per vendor behind one contract (`ProviderAdapter.complete(ProviderCall) -> ProviderReply`): Anthropic (official `anthropic` SDK, default, `claude-opus-5-5`), OpenAI and any OpenAI-compatible server (Ollama, vLLM, gateways), Google Gemini, and an offline fake. New vendors plug in by `adapter: "package.module:Class"` with no core change.
- The gateway owns what must behave the same everywhere: JSON-schema validation with one retry carrying the errors, normalised stop reasons (refusal, truncation), fallback to another profile (possibly another vendor) when a provider is unavailable or refuses, and a per-call cost ledger (`runs/ledger.jsonl`, no prompts, no keys).
- Switching: change a profile's `provider`/`model` in `config/llm.yaml`, or set `AGENTIC_LLM_PROFILE_<PROFILE>=<provider>:<model>`; change a key by changing the environment variable. The gateway reloads when the config file or overrides change.

## Consequences
- Vendor features that do not exist everywhere (Claude refusal fallbacks, prompt caching, effort) are applied inside the matching adapter and ignored elsewhere.
- Quality differs by vendor; the agent evals (blueprint §19) must pass on any vendor before it is used for a profile.
