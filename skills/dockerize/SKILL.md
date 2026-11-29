# Skill: dockerize

Write `Dockerfile` (python:3.13-slim base, non-root user, `pip install -r requirements.txt`, `uvicorn <app_entry.target>` on the port the deployment view gives), `requirements.txt` for the application, `compose.yaml` with exactly the services, ports, depends_on, volumes and environment variable names of the deployment view (values come from `.env`), (the application at `app_entry` already answers `/health`; add `backend/app/health.py` only if it does not), and `.env.example` listing every variable name with an empty value.
