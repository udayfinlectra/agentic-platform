# Skill: dockerize

Write the packaging files at exactly the paths in `<context>.packaging` (the folders and file names of the run's repository layout, `<context>.layout`; in the platform's default layout `Dockerfile`, `compose.yaml`, `requirements.txt` and `.env.example` at the repository root) and no file outside `<context>.file_scope`:
- `packaging.dockerfile`: python:3.13-slim base, non-root user, the repository copied into the image's working directory, `pip install -r <packaging.requirements>`, `PYTHONPATH` set to the folders in `<context>.pythonpath` inside that working directory ("." is the working directory itself), and `uvicorn <app_entry.target>` on the port the deployment view gives.
- `packaging.requirements`: the application's Python dependencies.
- `packaging.compose`: exactly the services, ports, depends_on, volumes and environment variable names of the deployment view (values come from `.env`). Docker Compose runs it with `--project-directory` at the repository root, so every relative path in it (build context `.`, `dockerfile: <packaging.dockerfile>`, volumes, env files) is relative to the repository root, not to the compose file's folder.
- `packaging.env_example`: every variable name with an empty value.

The application at `app_entry` already answers `/health`; add the route in `packaging.health` only if it does not (when `packaging.health` is empty, the application shell owns `/health`: write nothing for it).
