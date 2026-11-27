# Skill: api-design

Design the HTTP API that the frontend and tests will use, from the requirements' API needs and the components.

For each endpoint:
- `method` and `path`: REST style, plural nouns, ids as path parameters (`/leave-requests/{id}`), actions as sub-resources when they change state (`POST /leave-requests/{id}/approve`). All paths start with `/api/`.
- `summary`: one line.
- `component_id`: the backend component that implements it.
- `need_refs`: the API need ids (API-…) it serves; every API need must be served by at least one endpoint.
- `fr_refs`: the FRs it serves.
- `request_fields` / `response_fields`: field names (snake_case), matching the data model.
- `auth`: `public`, `user` (any signed-in user) or `role` (restricted; say which role in the summary).

No two endpoints may share the same method and path.
