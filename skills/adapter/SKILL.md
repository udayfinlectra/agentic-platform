# Skill: adapter

Write the port the application depends on (a `Protocol` or `ABC`, e.g. `PaymentGateway` with `create_checkout`, `refund`) and the adapter that implements it with the client: retries with backoff on 429/5xx, an idempotency key on every create/charge, a circuit breaker, and a fallback the caller can handle. For payments: amounts as integers in minor units with currency.
