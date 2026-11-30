# Skill: deployment-architecture

Describe how the solution runs locally with Docker Compose (the same topology Terraform will create later). Name services, not files: the Dockerfile, the compose file and the Terraform folder go where the folders and file names in task_context.layout (the repository layout) say, and the later stages write them there.

**services**: one per runnable part, typically `app` (backend + served frontend) and `db` (database). For each:
- `name`, `image` (official image for infrastructure such as `postgres:16`; empty when built from source), `build_context` (relative to the repository root, e.g. `.` for the app; empty for official images);
- `ports`: `"host:container"` strings, unique across services;
- `depends_on`: other service names;
- `env_vars`: names only (never values), e.g. `DATABASE_URL`, `SESSION_SECRET`;
- `component_ids`: components that run in this service.

**volumes**: named volumes for persistent data (e.g. `db-data`).

Keep it minimal: no reverse proxies, queues or caches unless a requirement needs them.
