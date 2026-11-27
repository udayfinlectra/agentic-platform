# Skill: webhooks

Write the webhook endpoint handler(s) for provider events: read the raw body, verify the signature header (`hmac.compare_digest` or the SDK's `construct_event`) with the secret from the environment, reject unsigned or stale events, process each event id once, and update the application's state only after verification.
