# Skill: security-review

Review the diff for security against the threat model: authentication and role checks on every endpoint whose auth is user/role, access to other users' data (IDOR), input validation, injection, secrets in code, unsafe defaults (debug on, permissive CORS), sensitive data in logs, and for payment code: card data stored or logged, missing idempotency keys, webhooks without signature checks, amounts as floats. Category must be `security`; a critical security finding blocks the run.
