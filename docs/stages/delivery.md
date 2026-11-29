# Delivery phase S11–S15 (implemented)

Blueprint §9, §9.1. Code: [`platform_core/stages/delivery.py`](../../platform_core/stages/delivery.py), [`platform_core/tools.py`](../../platform_core/tools.py).

Runs on the integrated topic branch after the build phase, as one scheduler run:

| Stage | What happens | Gate | Fails when |
|---|---|---|---|
| S11 Review | Scanners (bandit, semgrep, gitleaks) when installed; A8 sub-agents code-review and security-review per diff batch, in parallel, plus traceability-check; findings numbered REV-… | G-REVIEW (waivers for major/minor only) | any critical **security** finding: **E3**, cannot be waived |
| S12 Test run | The application's pytest suite runs in a separate process rooted in the application (`--rootdir`, its own config or `config/app-pytest.ini`; time limit, secrets stripped, `--import-mode=importlib`), JUnit + coverage parsed. Failing tests go to the **bug-fix agent** (below) on `<topic>--testfix` | G-TESTRUN (no Approve while tests fail; send back to Build) | never fails the task: the gate shows what still fails. Coverage below the threshold (90 % by default) needs a reason to approve |
| S13 Package | A10 dockerize ∥ release-notes: Dockerfile, compose.yaml, requirements.txt, .env.example, RELEASE_NOTES.md; checked against the architecture's deployment view; `docker compose config` when Docker runs; committed on `<topic>--package`, merged on approval | G-PACKAGE | missing files, compose services/ports differ from the architecture, env var missing or **with a value** in .env.example |
| S14 Local environment | `docker compose up -d --build`, health check, smoke GETs from the OpenAPI document; when it fails, the **bug-fix agent** on `<topic>--runfix` (Compose output and the application's logs), merged into the topic once the app runs | — | **E4** if the Docker engine is not running or the machine is the cause (port taken, no space); still unhealthy after the fix rounds (not retried; Resume tries again) |
| S14a Security testing | Every threat's `SEC-TEST-…` must exist in the tests; scanner results; OWASP ZAP baseline when the image is present | G-SECURITY | a threat without its test |
| S14b Performance testing | Performance targets from the NFRs; k6 when present | G-PERF | (reports only for now) |
| S14c Local acceptance | Summary with the local URL for the person to try; the app is stopped after the decision | G-LOCAL | — |
| S15 Pull request | PR body from the run's artifacts; **pushed and opened only if `push=True` and an `origin` remote exists**; hot fixes target `main` | G-PR | — |

**Honesty rules:** a tool that is not installed is reported as `not_run` with the reason; it is never treated as passing. On this machine today bandit, semgrep, gitleaks, trivy, pip-audit, ZAP and k6 are not installed, so those report `not_run` until you install them.

**Fixes found by the end-to-end tests:** generated per-component test folders collided in pytest's default import mode (now `importlib`), and threats on middleware components had no test task (the Planner now creates S10 tasks for middleware components, and check **P09** requires every threat to land on a tested component).

**Tests** ([`tests/test_delivery.py`](../../tests/test_delivery.py) and [`tests/test_deliver_fix_loop.py`](../../tests/test_deliver_fix_loop.py); pytest really runs on the generated repo, Docker and HTTP are faked): plan shape (security ∥ performance after the app is up), a full delivery run, E3 on a critical security finding, critical findings not waivable, E4 without Docker, package checks against the architecture, no push without permission or remote; failing tests fixed by the bug-fix agent and merged at approval, still-failing tests open G-TESTRUN without Approve and are not retried, send back at G-TESTRUN, a local-run failure fixed and merged before G-LOCAL, a busy port not sent to the agent, the send-back loop, and the application's own pytest root.

**Bug-fix agent** ([`platform_core/stages/autofix.py`](../../platform_core/stages/autofix.py)): per round, A14 `failure-triage`
reads the failures with the files they name and the code those tests import, and returns the cause, `fix_files` (may include a
test's setup, never removing `test_ac_*` / `test_sec_*`) and a plan; A5 (A7 for UI-only files) `scoped-fix` changes exactly those
files (K01–K06); the check runs again and the round is kept only when fewer things fail and nothing new fails, else its commit
is undone and the next round is told why. Rounds: `phases.delivery.fix_rounds` (3) in `config/orchestration.yaml`.

**Send back to Build** (G-REVIEW, G-TESTRUN): the gate card lists the build tasks and suggests those whose files have the
critical/major findings or the failures. The delivery run ends `sent_back`; `phases.deliver_with_send_back` writes a
`tasks_reopened` event for the build run (those tasks rerun with the comment and their problems; their gates are asked again),
resumes Build, then a `plan_reset` event starts Deliver over (old fix branches dropped). At most `max_send_backs` (2).

**Application entry** (`app_entry` in the architecture, check A12): tests import it, `dockerize` runs it, and the backend task
that owns it writes it (K10). poc-0003 failed because tests imported `backend.app.main` while the code had
`backend/app/core/main.py`, and because its pytest ran with the platform's own `pyproject.toml` (the app sat inside the platform).

**Not yet:** generated k6 load scripts, and running the tests inside a container instead of a local process.
