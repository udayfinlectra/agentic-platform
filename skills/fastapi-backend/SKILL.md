# Skill: fastapi-backend

Implement the component's endpoints with FastAPI: `<module_path>router.py` with an `APIRouter` exposing exactly the endpoint paths and methods assigned to this component (use the literal paths from the API contract, e.g. `/api/leave-requests/{id}/approve`), `<module_path>schemas.py` with Pydantic models, and `<module_path>service.py` with the logic. Enforce each endpoint's `auth` level with the `require_user` / `require_role` dependencies from the middleware component. Validate inputs; return clear 4xx errors.
