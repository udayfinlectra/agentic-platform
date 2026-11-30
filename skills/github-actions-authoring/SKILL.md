# Skill: github-actions-authoring

Use the folders and file names in task_context.layout (the `layout` in the context), never fixed paths.
Write `ci.yml` in `layout.workflows_dir` (one workflow, several jobs is fine):
- `on: pull_request` (branches: development and main) and `push` to development.
- Top-level `permissions: contents: read`.
- Jobs: lint (`ruff check .`), test (Python 3.13: `pip install -r <layout.requirements>`, then `pytest` on the `layout.tests` folders with `PYTHONPATH` set to the `layout.pythonpath` folders and coverage of the `layout.coverage` folders), build (`docker build -f <layout.dockerfile> .` from the repository root, no push), scan (`bandit -r` on the `layout.coverage` folders and `gitleaks` or `pip-audit`).
- Pin every action to a version tag (for example actions/checkout@v4, actions/setup-python@v5).
- No deploy, no `docker push`, no `terraform apply`, no literal credentials, no `pull_request_target`.
