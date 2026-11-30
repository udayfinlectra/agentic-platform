# Implementation status

Branch `development`. What runs today, how to run it, and what is still missing compared with the blueprint (`docs/blueprint-v2-approval-gates.md`). For a step-by-step guide see the [user manual](user-manual.md).

## Built and tested

| Phase | Stages | Agents | Gates | Doc |
|---|---|---|---|---|
| Foundation | LLM gateway (any vendor by config), scheduler (DAG, parallel, budgets, retries), run store, gate service, preflight, gates / orchestration / sub-agent config | — | E1 budget, E2 retries | `llm-gateway.md`, `orchestration-core.md`, `platform-services.md` |
| Langflow | GUI pipeline flows `agentic-delivery-pipeline` and `agentic-bug-fix` (a node per stage/phase, Human Input per gate with Approve / Request Changes / Rerun / Restart / Stop / Reject; steps, progress, outputs, plan, lineage, tokens and cost in the Playground); Run Settings with the application type (its groups shown or hidden), business domain, compliance and stack choices, each with Auto and Other, the repository layout (Auto, platform default, modular monorepo; resolved once per run and shown at G-STACK and in the output map) and the logo and brand (None, Auto, Manual, with the brand files location); flow JSON files in `workflows/langflow` loaded on every Langflow start, opening locked and without false "unsaved changes"; an empty Repository builds a new product in `agentic-apps/<run-id>` next to the platform; Stop / Resume / Start fresh at any time (resume skips finished work); costs include every phase; a Document node per stage; the approved documents committed into the layout's documents folder (`docs/` by default; none for the modular monorepo); Human Input gates via v2 workflows API; flows built in code | — | every G-* gate | `gui-pipeline.md`, `orchestration-core.md`, `user-manual.md` |
| Prerequisites setup | Stage P before S1 (Langflow node and `python -m platform_core.prereqs`): check only, auto install (winget, PyPI tools, Docker images, folders; never keys, accounts or administrator steps) or manual PowerShell steps, per phase, from `config/prerequisites.yaml` | — | stops the run only when a design item is missing | `platform-services.md` |
| Approval Inbox | local page on 127.0.0.1:7870 for every waiting gate (`--gates inbox`), with a side bar of runs: progress, tokens and cost per stage, the Stack & skills editor (`/skills?run=`) for G-STACK, and an outputs page per run (`/outputs?run=`: diagrams drawn, side by side with Langflow) | — | all | `platform-services.md` |
| Repository layouts | Profiles in `patterns/layouts/` (`python-web-v1`, the default and the original layout; `modular-monorepo`, e.g. AIMosaic): where each kind of component, its tests, UX, migrations and contract tests, the app entry and shell, workers, the packaging files, infrastructure, CI/CD, documents and the brand folder go, whether project memory is committed (`memory: false` in the modular monorepo), the topic branch (`agent/<run-id>` there) and whether modules may import each other (`isolate_modules`). Every layout path must stay inside the repository. Resolved once per run (the repository's `.agentic/layout.yaml` with `extends:`, else the Run Settings choice, else detected, else the default), kept in `runs/<id>/overrides/layout.yaml` and in the approved architecture; every stage reads its paths from it | — | A05 / A12 check component folders and the app entry against it; K11 test folders, K12 module imports | `user-manual.md` (3.9), `gui-pipeline.md`, `orchestration-core.md` |
| Memory | A15 Memory Keeper: `.agentic/memory/` committed after every phase (not for a layout with `memory: false`, e.g. the modular monorepo); decisions, architecture, security, perf baseline, hot-fix back-merges | A15 | — | `platform-services.md` |
| Design | S1 Intake, S2 URS, S3 Requirements, S3b Stack & skills (G-STACK: application type, domain, compliance and radio/checkbox stack choices with Auto and Other, SKILL.md edits per run or catalog), S3c Logo & brand (None passes through; Auto: 4 concepts with SVG logo, mark, favicon, palette, fonts, tagline, checks B01–B05, chosen on the run page; Manual: the person's files, check M01; committed into the layout's brand folder at the start of Build and given to the UX and UI agents), S4 Architecture (+ G-INT providers, W2 delta), S5 Plan (W2: affected components only) | A11, A13, A1, A2, A3, A22, A18, A0 | G-INTAKE, G-URS, G-REQ, G-STACK, G-BRAND, G-ARCH, G-PLAN | `stages/intake.md`, `stages/urs.md`, `stages/requirements.md`, `stages/brand.md` |
| Build | S6 UX, S7 Backend, S7c Integration (payments), S8 Middleware, S9 UI, S10 Tests; task worktrees, skill sub-agents on their own branches, Integrator | A4, A5, A19, A6, A7, A9, A16 | G-UX, G-BE, G-INTB, G-MW, G-UI, G-TESTS, E5 | `stages/build.md`, `stages/integration.md` |
| Fix (W3/W4) | S1 Intake, S2b Bug investigation (failing test first), S7b Scoped fix; hot fix from `main` | A11, A14, A5 / A7 | G-INTAKE, G-BUG, G-FIX | `stages/bugfix.md` |
| Delivery | S11 Review (+ bandit, semgrep, gitleaks), S12 Test run (rooted in the app) with the bug-fix agent, S13 Package (+ trivy fs), S14 Local run with the bug-fix agent, S14a Security (+ trivy image, ZAP), S14b Performance (k6 + baseline), S14c Local acceptance, S15 PR (rebase and re-test); send back to Build at G-REVIEW / G-TESTRUN | A8, A9, A10, A14, A5/A7, A17, A20, A21 | G-REVIEW, G-TESTRUN, G-PACKAGE, G-SECURITY, G-PERF, G-LOCAL, G-PR, E3, E4, E5 | `stages/delivery.md` |
| Release | S16 Delivery decision (scope + local/cloud target, default local), S17 Infra (Terraform, local Docker, tflint, checkov), S18 CI/CD (GitHub Actions, actionlint, act dry run), S19 Apply + rollback | W5, W6 | G-DELIVERY, G-INFRA, G-CICD, G-APPLY, E6 | `stages/release.md` |

324 tests (+1 live Langflow test, opt-in). Every check that decides pass/fail is code, not an LLM.

## Tools installed on this machine

`scripts/install-tools.ps1` installed tflint 0.66, actionlint 1.7.12, trivy 0.76.2, k6 1.2.3, gitleaks 8.30.1, act 0.2.98 (winget)
and checkov 3.4.11, semgrep 1.187, bandit 1.9.4 (venv `D:\GIT\.agentic-tools`). OWASP ZAP is a Docker image: run
`scripts\install-tools.ps1 -Only zap` once Docker Desktop is running. Open a new terminal so PATH includes the winget tools.

## Run it end to end

Needs an LLM key in `.env` for the configured vendor (`config/llm.yaml`). Each command asks at every gate in the terminal; add
`--gates inbox` to answer in the Approval Inbox instead (start it first with `python -m platform_core.inbox`).

New product:

```powershell
.\.venv\Scripts\python.exe -m platform_core.pipeline --need "Employees request leave; managers approve or reject; HR sees balances" --run-id run-0001
```

```powershell
.\.venv\Scripts\python.exe -m platform_core.phases build --run-id run-0001 --repo D:\GIT\leave-app
```

```powershell
.\.venv\Scripts\python.exe -m platform_core.phases deliver --run-id run-0001 --repo D:\GIT\leave-app
```

Merge the PR (or the topic branch) into `development`, then:

```powershell
.\.venv\Scripts\python.exe -m platform_core.phases release --run-id run-0001 --repo D:\GIT\leave-app
```

Enhancement of an existing product (design builds only what changed):

```powershell
.\.venv\Scripts\python.exe -m platform_core.pipeline --need "Email the manager when a request is submitted" --run-id run-0002 --work-type enhancement --name leave-approval-email --repo D:\GIT\leave-app
```

Bug fix (add `--hot` for a hot fix from `main`), then `deliver` with the same run id:

```powershell
.\.venv\Scripts\python.exe -m platform_core.phases fix --run-id fix-0001 --repo D:\GIT\leave-app --bug "Booking 5 days with 2 left makes the balance negative"
```

Add `--push` to `deliver` / `release` only when you want branches pushed and PRs opened.

## Not verified yet

| Item | Why | What it takes |
|---|---|---|
| Build, delivery and release with the real model | the PoC (run poc-0001, a to-do app) ran the design phase S1–S5 for real in the GUI pipeline ($3.74, 52 calls) and stopped at G-PLAN | approve G-PLAN with a Repository set, Docker Desktop running |
| Real `terraform init/plan/apply` from S17/S19 | the first `init` downloads the Docker provider; not done unattended | run the release phase once with Docker Desktop running |
| OWASP ZAP, trivy image scan, k6 against a running app, act dry run | need Docker Desktop running and a built app | start Docker Desktop, pull ZAP (`-Only zap`), run the delivery phase |
| checkov on the local profile | it parses the Terraform but has no Docker-provider rules (0 checks) | useful once a cloud profile exists |
| Prerequisites auto install on a clean machine | tested with a fake command runner; not yet run for real on a machine with missing items | run `python -m platform_core.prereqs --mode auto` on a new machine |
| Desktop, mobile and enterprise application types end to end | the choices, stack lines and skill notes are tested; no run has built such an app yet | a design-to-delivery run with that application type |
| Run Settings show/hide on the canvas | checked through Langflow's refresh API and tests, not clicked through in the editor | change the application type in the Run Settings node and look at the fields |
| Logo and brand with the real model | the stage, checks, run page chooser, approval and commit are tested offline with scripted concepts; no run has made real concepts yet | a run with Logo and brand *Auto*, choosing a concept and approving G-BRAND, through Build |
| The modular monorepo layout end to end | the profile, detection, paths, checks, output map and document rules are tested offline; no run has built into a modular monorepo (e.g. `D:\GIT\AIMosaic`) yet | a run with Repository `D:\GIT\AIMosaic` and Repository layout *Auto* or *Modular monorepo*, through Deliver |

tflint and checkov were run for real through the platform on a sample Terraform file (both exit 0).

## Gaps against the blueprint

| Gap | Blueprint | Notes |
|---|---|---|
| Cloud profile (remote state, OIDC, cost estimates) | §10 | G-DELIVERY already offers `cloud` (default `local`); it stays unavailable until this profile is built, which needs a cloud account and your choice of provider |
| Phase-internal gates on the canvas | §4.3, §16 | the GUI pipeline runs build / deliver / release as one node each; their own stage gates are answered in the Approval Inbox, not as canvas nodes |
| `max_parallel_runs` / `max_parallel_llm_calls` | §4.2 | configured in `orchestration.yaml` but not enforced yet (one run per command; LLM calls limited by `max_parallel_tasks`) |
| pip-audit, pip-licenses, authz test generation (A20), resource profiling (A21) | §9.1 | trivy covers dependency vulnerabilities; licences and generated authz tests are not built |
| Agent and skill evals (`evals/`) | §19 | skills name their eval folder; no golden projects yet |
| Experimental stack choices | `patterns/stack_options.yaml` | desktop and mobile applications (toolkits, packaging, no-server backend), non-Python backends, GraphQL / gRPC, SQL Server, MongoDB, Next.js, Cypress, Pact, Kubernetes, running without Docker, and most "Other (describe)" choices are offered with instructions, but the test run (S12) runs pytest, the local run uses Docker and some checks assume REST; each is marked experimental |
