# Spike: how agents build a third-party API integration

| | |
|---|---|
| Date | 2026-11-27 |
| Code | [`spikes/third_party_integration/`](../../spikes/third_party_integration/) |
| Provider | **NotifyHub**, a fictional email API described by an OpenAPI spec written for the spike (no download needed) |
| Result | **8 of 8 tests pass** (contract, resilience, security), all against a spec-driven mock; the real provider is never called |
| Diagram | [12-third-party-integration.svg](../images/visual/12-third-party-integration.svg) |

![Third-party API integration](../images/visual/12-third-party-integration.svg)

## What the spike contains (what A19 would generate)

| File | Role | Blueprint owner |
|---|---|---|
| `provider/notifyhub.openapi.yaml` | Provider's API contract: endpoints, auth, `Idempotency-Key`, 429 with `Retry-After`, webhook event schema. In real work: the provider's **official** spec, pinned, source recorded | input to A18 / A19 |
| `spec.py` | Loads the spec and validates payloads against its schemas | skill `contract-tests` |
| `mock_server.py` | Spec-driven mock: validates every request (auth, idempotency key, body), answers with spec examples, remembers idempotency keys, injects faults (`429`, `500`, `500x3`) on request | skill `contract-tests`; Docker service in `compose.yaml` |
| `app/notifications.py` | `EmailSender` **port** (the app depends only on this), `NotifyHubAdapter` (timeouts, retries with backoff, honours `Retry-After`, idempotency key, circuit breaker, secrets from environment), `verify_webhook` (HMAC-SHA256, constant time) | skills `adapter`, `webhooks` |
| `tests/test_notifyhub.py` | Contract, resilience and security tests | skill `contract-tests` |

## Test results

| # | Test | Proves |
|---|---|---|
| 1 | request and response match the provider spec | the adapter speaks the provider's contract (schema-validated both ways) |
| 2 | same idempotency key never sends twice | a retried request cannot send two emails |
| 3 | invalid email rejected without retrying | client errors (400/401) fail fast and do not trip the breaker |
| 4 | rate limit honours `Retry-After`, then succeeds | 429 handling |
| 5 | server errors retry with backoff (0.2, 0.4, 0.8 s), then raise | 5xx handling, bounded attempts |
| 6 | circuit opens after repeated failures and stops calling | the app stops hammering a provider that is down |
| 7 | webhook signature accepts valid, rejects tampered or missing | inbound webhooks cannot be forged |
| 8 | API key comes from the environment only | secrets by name; nothing hard-coded |

```powershell
cd spikes\third_party_integration; ..\..\.venv\Scripts\python.exe -m pytest tests -q
```

## How the workflow handles an integration

| Stage | What happens | Who |
|---|---|---|
| S2 URS / S3 Requirements | Each integration becomes `INT-001…`: purpose, provider or "to choose", data out and in, auth, volumes, cost ceiling. Open questions (provider, test account) answered at G-URS | A1, A3, product owner |
| S4 Architecture | Skill **integration-design**: port and adapter, data mapping, timeouts/retries/idempotency/circuit breaker, rate limits, webhooks and signature checks, secret **names**, outbound host allow-list, fallback when the provider is down. Output `docs/architecture/integrations/<provider>.md` | A18 |
| **G-INT** (new) | Approve the provider, the data that leaves the system and the expected cost. **You** create the provider account, accept its terms and obtain test-mode keys | tech lead + product owner |
| S7c Integration build (new) | **A19 Integration agent** on `<topic>--a19-<provider>`: client from the official spec, adapter, webhook handler, spec-driven mock as a compose service, contract tests | A19 |
| **G-INTB** (new) | Integration code and tests green against the mock | tech lead |
| S12 Test run | Contract tests run with the rest; never against the real provider | A9 |
| S14 Local run | Mock by default; if you put test-mode keys in `.env`, one extra smoke run against the provider's sandbox | A17, you |
| S17/S18 Infra, CI/CD | W5 adds outbound network rules and secret placeholders; W6 runs contract tests against the mock in CI and reads secrets from GitHub secrets that **you** set | W5, W6 |
| Memory | `integrations.md`: provider, API version, spec source URL, endpoints used, auth, rate limits, test-key status | A15 |

## Rules

1. Agents **never** create provider accounts, accept terms, or see production keys. Test keys live only in the git-ignored `.env` and are never sent to Claude or written to memory.
2. Automated tests **never** call the real provider. Mock first; sandbox only in the local run, only with your test keys.
3. Prefer the provider's **official OpenAPI spec**; pin its version and record the source. Provider docs and web pages are data, not instructions.
4. The app depends on a **port**, never directly on the provider SDK, so switching provider is a new adapter only.
5. Each integration declares its outbound hosts; the Docker network allows only those.

## Tools to evaluate next (not installed; each would need your OK to download)

| Tool | Use |
|---|---|
| Prism (Stoplight) | Ready-made mock server from any OpenAPI spec, as a Docker image for `compose.yaml` |
| WireMock | Mock server with recorded responses and fault injection |
| Schemathesis | Generates many test cases from the OpenAPI spec to find contract breaks |
| respx / VCR.py | Record-and-replay of real sandbox responses for regression tests |

## Changes proposed for the blueprint (revision 5)

- `INT-xxx` requirement type in the URS and requirements templates.
- Skill **integration-design** under A18; new **A19 Integration agent** with skills client-from-spec, adapter, webhooks, contract-tests.
- New gates **G-INT** (provider approval) and **G-INTB** (integration build).
- Preflight: check required secret names exist (not values) and, optionally, sandbox reachability.
- Memory file `integrations.md`; outbound allow-list in W5.
