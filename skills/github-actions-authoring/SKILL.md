# Skill: github-actions-authoring

Write `.github/workflows/ci.yml` (one workflow, several jobs is fine):
- `on: pull_request` (branches: development and main) and `push` to development.
- Top-level `permissions: contents: read`.
- Jobs: lint (`ruff check .`), test (`pytest` with coverage, Python 3.13), build (`docker build` of the Dockerfile, no push), scan (`bandit -r backend` and `gitleaks` or `pip-audit`).
- Pin every action to a version tag (for example actions/checkout@v4, actions/setup-python@v5).
- No deploy, no `docker push`, no `terraform apply`, no literal credentials, no `pull_request_target`.
