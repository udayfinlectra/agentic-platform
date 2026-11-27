# Skill: contract-tests

Write pytest contract tests inside `tests/` for the integration: a spec-driven mock of the provider (no live host), request/response shape checks, retry on 429, no double charge with the same idempotency key, forged webhook rejected, and for payments: no card data accepted or stored.
