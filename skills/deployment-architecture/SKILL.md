# Skill: deployment-architecture

Describe how the solution runs locally with Docker Compose (the same topology Terraform will create later).

**services**: one per runnable part, typically `app` (backend + served frontend) and `db` (database). For each:
- `name`, `image` (official image for infrastructure such as `postgres:16`; empty when built from source), `build_context` (e.g. `.` for the app; empty for official images);
- `ports`: `"host:container"` strings, unique across services;
- `depends_on`: other service names;
- `env_vars`: names only (never values), e.g. `DATABASE_URL`, `SESSION_SECRET`;
- `component_ids`: components that run in this service.

**volumes**: named volumes for persistent data (e.g. `db-data`).

Keep it minimal: no reverse proxies, queues or caches unless a requirement needs them.
