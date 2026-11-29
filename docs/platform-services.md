# Platform services: Approval Inbox, project memory, configuration, tools

## Approval Inbox (blueprint §16.4)

A local page at **http://127.0.0.1:7870** listing every waiting gate of every run, grouped by run, with the inputs each gate
needs (answers to open questions, provider approvals at G-ARCH, the scope at G-DELIVERY, a new budget at G-PLAN, work-type
corrections at G-INTAKE, waivers at G-REVIEW, a required reason for E6 accept). Artifacts open as JSON from each card.

```powershell
.\.venv\Scripts\python.exe -m platform_core.inbox
```

Then run any phase with `--gates inbox`. The right-hand side bar lists the latest runs: overall progress, each stage's status, and tokens (input / output) and cost per stage with the total, read from the gateway's ledger (`runs/ledger.jsonl`). Requests and decisions are files under `runs/<id>/inbox/`; the run's own append-only
approval records and artifact-hash check are unchanged. The server only listens on 127.0.0.1 and refuses cross-origin posts.

### Run page: Langflow with a side bar of outputs and approvals

`/outputs?run=<run-id>` (linked as **Outputs →** on each run in the side bar, from Run Settings and from every stage result in
the Playground) shows Langflow (the run's flow, from the run's settings or `runs/langflow-flows.json`) with a side bar on the
right that can be hidden or shown (**Hide side bar** / ✕, the **Outputs · Approvals** edge tab) and resized:

- **Outputs** tab: the run's progress, then Overview (run plan, lineage, tokens and cost), P Prerequisites (the report the P node
  saved to `runs/<id>/docs/prerequisites.md`) and each stage with its status and cost; the selected stage's full document with the
  Mermaid diagrams drawn and tables at full width; **Follow the run** jumps to the newest output;
- **Approvals** tab (`&tab=approvals`): the run card (progress, stages, tokens and cost) and this run's waiting gates with the
  same cards as the Inbox (`platform_core/inbox/gate_cards.py`, shared by both pages), posting to `/api/decide`;
- **Live** tab (`&tab=live`): the run's Playground messages from Langflow (`GET /api/messages?run=`, which reads
  `/api/v1/monitor/messages` with the `.env` sign-in, `platform_core/inbox/live.py`), refreshed every few seconds;
- **Stop / Resume / Start fresh** (`POST /api/run/stop|resume|fresh`, `platform_core/run_control.py`), also on the Inbox run
  cards. Stage statuses include **running** (with task counts for the phases), **failed** (with the error) and **stopped**.

The documents come from the agents, so they are sanitised (DOMPurify) before they are shown and Mermaid runs in strict mode. The
page loads marked, DOMPurify and Mermaid from cdn.jsdelivr.net; without internet it shows the documents as plain text.

### Stack & skills editor (G-STACK)

`/skills?run=<run-id>` shows the run's application type, domain, compliance and stack as radio buttons (one choice) and checkboxes
(several) from `patterns/stack_options.yaml`, and every SKILL.md the later stages use, editable. Changing the application type
shows only the groups and options for it; hidden groups are not sent. "Other (describe)" opens a text box. Choices write `runs/<id>/overrides/stack.yaml` and
add notes to the affected skills; skill edits write `runs/<id>/overrides/skills/<name>/SKILL.md` (this run) or the catalog (version
bump plus agent pins). The agents use the run's versions automatically (`skills.use_overlay`); calls made with an edited skill are
marked "edited for this run".

## Project memory, A15 Memory Keeper (blueprint §13)

`.agentic/memory/` in the target repo, committed on the topic branch at the end of every phase (`docs(memory): ...`), so it is
reviewed in the PR. Release-phase memory goes on the `infra/<name>` branch.

| File | From |
|---|---|
| `state.json` | runs, last work type and topic, open hot-fix back-merges |
| `decisions.md` | every gate decision of every run (comment text redacted) |
| `architecture.json`, `architecture.md`, `modules.md` | the approved architecture (input of W2 deltas) |
| `security.md` | threats, mitigations, test IDs, waivers |
| `perf-baseline.json` | the last passing k6 run (S14b compares against it; > 10 % slower p95 needs a reason at G-PERF) |
| `integrations.md`, `infra.md`, `pipelines.md` | provider approvals, release docs |
| `runs/<run-id>/` | the stage records and a run summary |

Values that look like secrets are redacted before writing.

## Configuration (blueprint §16.5)

| File | Read by | Controls |
|---|---|---|
| `config/gates.yaml` | `PolicyGates` around every reviewer | reviewer role per gate, decisions offered (e.g. E6: accept · send back · stop), where waivers are allowed; a decision from someone outside the role is refused when roles name people |
| `config/orchestration.yaml` | `phases` | parallel tasks, attempts, change rounds per phase; budgets per phase |
| `config/subagents.yaml` | build stages | depth 1, max sub-agents per agent, `own_branches`, which skills run as separate sub-agents |
| `config/delivery.yaml` | release, tools | profile, Terraform state, apply checks, the tools venv |

With `own_branches: true` each split skill commits on `<topic>--<agent>-<skill>` (cut from the topic) and the parent merges them
into its task branch; a conflict between siblings is E5.

## Tools

`scripts/install-tools.ps1` installs what the stages use (re-runnable; `-Check` reports only, `-Only name,...` limits it):

| Tool | How | Used in |
|---|---|---|
| tflint, actionlint, trivy, k6, gitleaks, act | winget (per user) | S17, S18, S13/S14a, S14b, S11, S18 |
| checkov, semgrep, bandit | own venv `D:\GIT\.agentic-tools` (kept apart from Langflow's packages) | S17, S11 |
| OWASP ZAP | Docker image `zaproxy/zap-stable` (needs Docker Desktop running) | S14a |

`platform_core.tools.tool_command()` finds a tool on PATH or in the tools venv (checkov runs as `python -m checkov.main`,
because its Windows launcher picks up the wrong Python). Preflight lists all of them (optional checks). A missing tool is
reported `not_run`, never faked.

What each adds:
- **S13**: `trivy fs` dependency scan of the packaged tree.
- **S14a**: `trivy image` on every image of the local compose run; a critical vulnerability is E3 (cannot be waived).
- **S14b**: a k6 script generated from the OpenAPI GET endpoints, thresholds from the performance NFRs (strictest p95; error
  rate < 1 %); compared with the memory baseline.
- **S18**: `act -n pull_request` dry run of the workflows (needs Docker running).
- **checkov** has no rules for the Terraform Docker provider, so on the local profile it parses but reports 0 checks; it
  matters for the cloud profile.

Tests never depend on what is installed: `tests/conftest.py` makes every external tool look missing unless a test marks it
with `@pytest.mark.tools(...)`.

## Prerequisites setup (stage P: check, auto, manual)

`config/prerequisites.yaml` lists what each phase needs (design, build, delivery, release; each phase includes the earlier ones),
how to check it and how to install it. `platform_core/prereqs.py` runs it from the command line or from the **P** node in Langflow
(Run Settings → *Prerequisites setup*):

```powershell
.\.venv\Scripts\python.exe -m platform_core.prereqs --mode check --phase all
.\.venv\Scripts\python.exe -m platform_core.prereqs --mode manual --phase delivery --out prereqs.md
.\.venv\Scripts\python.exe -m platform_core.prereqs --mode auto --phase release
```

| Mode | Does |
|---|---|
| check | reports each item as ok or missing, with the version found (older than the minimum counts as missing) |
| manual | the report plus the PowerShell command and steps for every missing item |
| auto | installs missing items one by one (winget, PyPI tools in the tools venv, Docker image pulls, copy `.env.example`, create folders, start Docker Desktop) and checks again; asks first unless `--yes` |

Secrets (API keys), accounts and sign-ins (`gh auth login`, Langflow), and steps that need an administrator or a restart (Docker
Desktop, WSL) are never automated; they always come back as manual steps. Checks read environment variable names only, never
their values.

## Local deployment prerequisites (preflight)

The local profile deploys with **Terraform's Docker provider** (`kreuzwerker/docker`). `python -m platform_core.preflight --release`
makes these checks required (without `--release` they are reported, not required):

| Check | Why |
|---|---|
| Terraform 1.9 or later | the generated code sets `required_version` |
| Docker in Linux containers mode | the app and database images are Linux images |
| Docker engine endpoint (`\\.\pipe\docker_engine` on Windows, or `DOCKER_HOST`) | the provider talks to the engine itself, not through the Docker CLI |
| Docker provider available | the first `terraform init` downloads it from registry.terraform.io unless `terraform.plugin_cache_dir` has it (warning only) |
| Terraform state folder writable | state lives outside the repository (`terraform.state_dir`) |
