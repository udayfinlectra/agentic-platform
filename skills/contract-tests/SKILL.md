# Skill: contract-tests

Write pytest contract tests for the integration in its contract tests folder `layout.contract_tests` (the folders and file names in `task_context.layout`, e.g. `tests/payment-gateway-contract/` or `tests/contract/payments/`): a spec-driven mock of the provider (no live host), request/response shape checks, retry on 429, no double charge with the same idempotency key, forged webhook rejected, and for payments: no card data accepted or stored. Import the integration's code through its package `layout.package`.
