# LLM gateway: switch vendor or key without touching a flow

The platform's flows never name an LLM vendor, model or key. Every agent node in Langflow (the **LLM Agent** node under *agentic_platform*) only says which agent it is, e.g. `a01-urs-author`. [`config/llm.yaml`](../config/llm.yaml) decides the rest. Decision: [ADR-0011](decisions/ADR-0011-provider-agnostic-llm-gateway.md).

```
Flow node (agent_id) ──► agents: a01-urs-author → profile "author"
                          profiles: author → provider "anthropic", model "claude-opus-5-5", effort, max_tokens, price
                          providers: anthropic → adapter "anthropic", credential "ANTHROPIC_API_KEY"
                                                                         └─ value read from the environment
```

## Common changes

| I want to … | Do this | Flow change |
|---|---|---|
| Rotate a key | Put the new value in the variable named by `credential` (e.g. `ANTHROPIC_API_KEY` in `.env`) and restart Langflow | none |
| Move one profile to another vendor | In `config/llm.yaml`, change that profile's `provider` and `model` | none |
| Try another vendor quickly | `AGENTIC_LLM_PROFILE_AUTHOR=openai:<model-id>` (or any `<PROFILE>`) | none |
| Use a local model | Point the `ollama` provider's `base_url` at the server, set a profile to `provider: ollama` | none |
| Add a vendor that is not built in | Write an adapter class implementing `ProviderAdapter.complete` and set `adapter: "my_pkg.my_module:MyAdapter"` | none |
| Survive an outage | Add `fallback: <other-profile>` to a profile (the other profile may use another vendor) | none |
| Run with no key at all | Point a profile at the `fake` provider (scripted, offline) | none |

Config changes take effect on the next call; the gateway reloads when the file or the override variables change.

## Built-in adapters

| Adapter | SDK | Notes |
|---|---|---|
| `anthropic` | `anthropic` | Default (`claude-opus-5-5`). Streaming, structured output via `output_config.format`, explicit `effort`, prompt caching on the system prompt, server-side refusal fallbacks (`server_side_fallback: true`) |
| `openai_compatible` (alias `openai`) | `openai` | OpenAI and any compatible server. Options: `max_tokens_param`, `strict_schema`, `reasoning_effort` |
| `gemini` | `google-genai` | JSON output via `response_json_schema` |
| `fake` | — | Offline, scripted; tests and dry runs |

Every adapter returns the same result shape (`text`, parsed `data`, token `usage`, normalised `stop_reason`), so nothing downstream changes with the vendor. The gateway validates JSON against the requested schema (one retry with the errors as feedback), turns refusals and truncation into typed errors, tries the profile's fallback when a vendor is unavailable or refuses, and writes one line per call to `runs/ledger.jsonl` (tokens, cost, latency; never prompts or keys).

## Loading the node in Langflow

```powershell
$env:LANGFLOW_COMPONENTS_PATH="D:\GIT\agentic-platform\platform_components"; $env:PYTHONPATH="D:\GIT\agentic-platform"; .\.venv\Scripts\langflow.exe run --env-file .env
```

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

42 tests, no network: config validation and overrides, gateway routing, schema retry, fallback, refusal and truncation, ledger, each adapter's request and reply mapping against fake SDK clients, the same request running on Anthropic, OpenAI and Gemini, and the Langflow node switching vendor through an environment override.
