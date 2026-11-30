# Skill: adapter

Write the port the application depends on (a `Protocol` or `ABC`, e.g. `PaymentGateway` with `create_checkout`, `refund`) and the adapter that implements it with the client, inside the integration's code folder `layout.code` (the folders and file names in `task_context.layout`; the adapter in `<layout.code><layout.files.adapters>` when it names one): retries with backoff on 429/5xx, an idempotency key on every create/charge, a circuit breaker, and a fallback the caller can handle. For payments: amounts as integers in minor units with currency.
