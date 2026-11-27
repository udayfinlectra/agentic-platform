# Release phase S16–S19: Infra (W5) and CI/CD (W6)

Runs after the topic branch's pull request is merged into `development`. Default target is **Docker on this machine**: Terraform's Docker provider with local state. GitHub Actions builds and checks every pull request; it never deploys. Cloud (remote state, OIDC, cost estimates) is a later profile in `config/delivery.yaml`.

```
S16 G-DELIVERY ──► S17 W5 Infra ──► G-INFRA ──┐
   both·infra·      (E6 if destructive)       ├──► S19 G-APPLY ──► S19b apply + smoke test ──► rollback on failure
   cicd·skip   ──► S18 W6 CI/CD ──► G-CICD ───┘
```

| Stage | What happens | Gate |
|---|---|---|
| S16 Delivery decision | Refuses unless the topic branch is merged into `development`. The person picks the scope (both · infra · cicd · skip) and the **deployment target** (local · cloud; left blank = `profile` in `config/delivery.yaml`, **local**). Gates outside the scope are recorded as approved by `platform` without asking | **G-DELIVERY** (asked again without a valid scope, or with a target that is not available) |
| S17 Infra (W5) | Agent writes Terraform under `infra/`; checks T01–T07; on branch `infra/<name>` from `development`: `terraform fmt`, `init` (state path passed in, outside the repo), `validate`, tflint and checkov (installed by `scripts/install-tools.ps1`; `not_run` when missing), `plan`, `show -json`. A failed check, validate or plan goes back to the agent (2 attempts, then E2) | **G-INFRA**; **E6** first if the plan deletes or replaces resources |
| S18 CI/CD (W6) | Agent writes `.github/workflows/`; checks C01–C08; actionlint when installed; committed on `cicd/<name>`. Dry run `act -n pull_request` on the committed workflows (needs act and a running Docker engine, else `not_run`) | **G-CICD** |
| S19 Apply approval | Refuses when `.env` lacks a value the plan needed; shows what will be applied | **G-APPLY** |
| S19b Apply | `terraform apply` of the approved commit, then `GET /health` on the app URL (Terraform output). On failure: re-apply the last applied commit, or `terraform destroy` of the new resources when nothing was applied before; the run fails with the reason | — |

On G-INFRA / G-CICD approval: `docs/infra.md` / `docs/pipelines.md` are written and a PR to `development` is opened **only** with `--push` and an `origin` remote; otherwise recorded as `not_pushed`.

## Deployment target

`config/delivery.yaml` → `targets` lists what G-DELIVERY offers. `local` (Docker on this machine) is available and the default.
`cloud` is offered but marked `available: false` until the cloud profile (remote state, OIDC, cost estimates) is built; choosing
it asks again with that reason, and S17 refuses an unavailable target even if the gate were bypassed. The decision is stored in
`delivery_scope.json` (`target`, `target_defaulted`) and shown in the infra result and at G-INFRA / G-APPLY.

## Checks (no LLM)

`governance/infra_checks.py`

| ID | Rule |
|---|---|
| T01 | Contract, file scope `infra/**`, no secrets, size (K01–K06) |
| T02 | Docker provider `kreuzwerker/docker` with a version constraint; no cloud providers in the local profile |
| T03 | `backend "local" {}` only, without a path in code; no remote backend, no `cloud {}` |
| T04 | Secret-like variables are `sensitive = true` with no default; no literal credentials; no `.tfvars` / `.tfstate` committed |
| T05 | Every service of the deployment view has a `docker_container` publishing its ports |
| T06 | External images pinned to a tag (no `latest`, no untagged) |
| T07 | `required_version` set |

`governance/cicd_checks.py`

| ID | Rule |
|---|---|
| C01 | Contract, file scope `.github/workflows/**`, no secrets, size |
| C02 | Valid YAML with `on` and `jobs` |
| C03 | Runs on `pull_request` (including `development` when branches are filtered) |
| C04 | Lint, tests, container build, security scan all present |
| C05 | No literal credentials, no `docker login -p` |
| C06 | No deploy or publish (`terraform apply`, `docker push`, `ssh`, `kubectl apply`, `helm`) |
| C07 | Every `uses:` pinned to a version tag or a commit SHA |
| C08 | Top-level `permissions` least privilege; no `pull_request_target` |

## Secrets

Terraform variables are named after the environment variable in lower case (`SESSION_SECRET` → `var.session_secret`). At plan and apply time the platform writes the values found in the project's `.env` to a temporary `infra/platform.auto.tfvars.json` (git-ignored) and deletes it right after. Plan uses placeholders for missing values and says so; G-APPLY refuses until they are in `.env`. Agents never see the values.

## State and rollback

State: `config/delivery.yaml` → `terraform.state_dir` (default `D:\GIT\.agentic-state\<repo>-<name>.tfstate`). The last successful apply is recorded next to it (`.last_applied.json`) and used for rollback.

## Run it

```powershell
.\.venv\Scripts\python.exe -m platform_core.phases release --run-id run-0001 --repo D:\GIT\leave-app
```

The first `terraform init` downloads the Docker provider from the Terraform registry (set `terraform.plugin_cache_dir` to reuse it across projects).

## Tests

`tests/test_release.py` (38): every T and C check with good and bad input, plan classification, and full S16–S19 runs on a real git repo with Terraform/Docker/HTTP faked: both/skip/cicd-only scopes, not-merged refusal, E6 send back → accept with reason, E6 stop, placeholders blocking G-APPLY, failed smoke test → destroy, failed apply → rollback to the last applied commit, Terraform missing.
