# Implementation status

Branch `feature/llm-gateway-foundation`. What runs today, how to run it, and what is still missing compared with the blueprint (`docs/blueprint-v2-approval-gates.md`).

## Built and tested

| Phase | Stages | Agents | Gates | Doc |
|---|---|---|---|---|
| Foundation | LLM gateway (any vendor by config), scheduler (DAG, parallel, budgets, retries), run store, gate service, preflight | — | E1 budget, E2 retries | `llm-gateway.md`, `orchestration-core.md` |
| Langflow | Human Input gates via v2 workflows API, flows built in code, live test | — | every G-* gate | `orchestration-core.md` |
| Design | S2 URS, S3 Requirements, S4 Architecture (+ G-INT providers), S5 Plan | A1, A2, A3, A18, A0 | G-URS, G-REQ, G-ARCH, G-PLAN | `stages/urs.md`, `stages/requirements.md` |
| Build | S6 UX, S7 Backend, S7c Integration (payments), S8 Middleware, S9 UI, S10 Tests; task worktrees, Integrator | A4, A5, A19, A6, A7, A9, A16 | G-UX, G-BE, G-INTB, G-MW, G-UI, G-TESTS, E5 | `stages/build.md`, `stages/integration.md` |
| Delivery | S11 Review (+ scanners), S12 Test run, S13 Package, S14 Local run, S14a Security, S14b Performance, S14c Local acceptance, S15 PR | A8, A9, A10, A17, A20, A21 | G-REVIEW, G-TESTRUN, G-PACKAGE, G-SECURITY, G-PERF, G-LOCAL, G-PR, E3, E4 | `stages/delivery.md` |
| Release | S16 Delivery decision, S17 Infra (Terraform, local Docker), S18 CI/CD (GitHub Actions), S19 Apply + rollback | W5, W6 | G-DELIVERY, G-INFRA, G-CICD, G-APPLY, E6 | `stages/release.md` |

239 tests (+1 live Langflow test, opt-in). Every check that decides pass/fail is code, not an LLM.

## Run it end to end

Needs an LLM key in `.env` for the configured vendor (`config/llm.yaml`); each command asks you at every gate in the terminal.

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

Add `--push` to `deliver` / `release` only when you want branches pushed and PRs opened.

## Not verified yet

| Item | Why | What it takes |
|---|---|---|
| A real LLM run | no API key configured on this machine | key in `.env`, then the design phase command above (estimate $1–3 for design on the default model) |
| Real `terraform init/plan/apply` from S17/S19 | the first `init` downloads the Docker provider; not done unattended | run the release phase once with Docker Desktop running |
| tflint, checkov, actionlint, act, trivy, semgrep, gitleaks, OWASP ZAP, k6 | not installed; reported `not_run`, never faked | install the ones you want; the stages pick them up |

## Gaps against the blueprint

| Gap | Blueprint | Notes |
|---|---|---|
| S1 Intake + context (A11, A13) and G-INTAKE | §4 | design starts from a need string; no repo inspection or overlap scan yet |
| Enhancement deltas (W2) | §5–6 | URS / architecture deltas on an existing repo; today every run designs from scratch |
| Bug fix and hot fix flows (W3/W4): S2b investigation (A14), G-BUG, S7b scoped fix, G-FIX | §4.2 | not built |
| Memory Keeper (A15): `.agentic/memory/` updates after each phase | §13 | only the initial `project.md`; run docs are written under `runs/<id>/docs/` |
| Approval Inbox UI (`127.0.0.1:7870`) | §16 | gates are answered in the terminal or the Langflow Human Input card |
| `config/gates.yaml`, `orchestration.yaml`, `subagents.yaml` | §16.5 | reviewer roles, parallel limits and retries are code defaults today |
| Sub-agents on their own branches (depth 1) | §7 | skills run in parallel inside one task, on the task's branch |
| S15 rebase-and-retest when `development` moved | §9 | the PR is opened from the topic as is |
| k6 load scripts, trivy image scan in S13 | §9.1 | reported `not_run` |
| Cloud profile (remote state, OIDC, cost estimates) | §10 | `profile: cloud` is reserved in `config/delivery.yaml` |
| Build / delivery / release as Langflow flows | §16 | the scheduler drives them; Langflow is used for gates |
