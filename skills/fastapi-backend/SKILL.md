# Skill: fastapi-backend

Implement the component's endpoints with FastAPI: `<module_path>router.py` with an `APIRouter` exposing exactly the endpoint paths and methods assigned to this component (use the literal paths from the API contract, e.g. `/api/leave-requests/{id}/approve`), `<module_path>schemas.py` with Pydantic models, and `<module_path>service.py` with the logic. Enforce each endpoint's `auth` level with the `require_user` / `require_role` dependencies from the middleware component. Validate inputs; return clear 4xx errors.

When `app_entry.you_write_it` is true, also write the application entry `app_entry.file`: it defines `app_entry.object`, the
FastAPI application, includes the router of every backend component (`app_entry.routers`, import each `router` from those
modules), installs the middleware component's code (`app_entry.middleware`), serves the frontend files, and answers
`GET /health` with 200. Everyone imports the application from there (`app_entry.target`); do not create another one.
