# Delivery phase S11–S15 (implemented)

Blueprint §9, §9.1. Code: [`platform_core/stages/delivery.py`](../../platform_core/stages/delivery.py), [`platform_core/tools.py`](../../platform_core/tools.py).

Runs on the integrated topic branch after the build phase, as one scheduler run:

| Stage | What happens | Gate | Fails when |
|---|---|---|---|
| S11 Review | Scanners (bandit, semgrep, gitleaks) when installed; A8 sub-agents code-review and security-review per diff batch, in parallel, plus traceability-check; findings numbered REV-… | G-REVIEW (waivers for major/minor only) | any critical **security** finding: **E3**, cannot be waived |
| S12 Test run | The project's pytest suite runs in a separate process (time limit, secrets stripped from the environment, `--import-mode=importlib`), JUnit + coverage parsed | G-TESTRUN | no tests, any failure/error, timeout, coverage below the threshold (90 % by default) |
| S13 Package | A10 dockerize ∥ release-notes: Dockerfile, compose.yaml, requirements.txt, .env.example, RELEASE_NOTES.md; checked against the architecture's deployment view; `docker compose config` when Docker runs; committed on `<topic>--package`, merged on approval | G-PACKAGE | missing files, compose services/ports differ from the architecture, env var missing or **with a value** in .env.example |
| S14 Local environment | `docker compose up -d --build`, health check, smoke GETs from the OpenAPI document | — | **E4** if the Docker engine is not running; unhealthy app |
| S14a Security testing | Every threat's `SEC-TEST-…` must exist in the tests; scanner results; OWASP ZAP baseline when the image is present | G-SECURITY | a threat without its test |
| S14b Performance testing | Performance targets from the NFRs; k6 when present | G-PERF | (reports only for now) |
| S14c Local acceptance | Summary with the local URL for the person to try; the app is stopped after the decision | G-LOCAL | — |
| S15 Pull request | PR body from the run's artifacts; **pushed and opened only if `push=True` and an `origin` remote exists**; hot fixes target `main` | G-PR | — |

**Honesty rules:** a tool that is not installed is reported as `not_run` with the reason; it is never treated as passing. On this machine today bandit, semgrep, gitleaks, trivy, pip-audit, ZAP and k6 are not installed, so those report `not_run` until you install them.

**Fixes found by the end-to-end tests:** generated per-component test folders collided in pytest's default import mode (now `importlib`), and threats on middleware components had no test task (the Planner now creates S10 tasks for middleware components, and check **P09** requires every threat to land on a tested component).

**Tests** ([`tests/test_delivery.py`](../../tests/test_delivery.py), 9; pytest really runs on the generated repo, Docker and HTTP are faked): plan shape (security ∥ performance after the app is up), a full delivery run, E3 on a critical security finding, critical findings not waivable, E4 without Docker, failing generated tests stop the run, package checks against the architecture, and no push without permission or remote.

**Not yet:** routing a test failure back to the build stage that owns the code (today it stops the run with the failing tests listed), generated k6 load scripts, and running the tests inside a container instead of a local process.
