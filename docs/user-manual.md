# User manual

A step-by-step guide for a developer or an agent user. It covers the one-time setup, starting the services, running the agentic
pipeline from the Langflow GUI, deciding at each gate, and what to do when something goes wrong. Commands are for PowerShell,
run from the repository folder (`D:\GIT\agentic-platform`).

| You want to | Go to |
|---|---|
| Set up a new machine | [1. One-time setup](#1-one-time-setup) |
| Start Langflow and the Approval Inbox | [2. Start the services](#2-start-the-services) |
| Build something from the Langflow GUI | [3. Run the delivery pipeline](#3-run-the-delivery-pipeline-in-langflow) |
| Give the product a logo and brand (generated concepts or your own files) | [3.7 G-BRAND: logo and brand](#37-g-brand-logo-and-brand) |
| Build into a repository with its own folder structure (e.g. a modular monorepo) | [3.9 Repository layout profiles](#39-repository-layout-profiles) |
| Fix a bug | [5. Bug fixes and hot fixes](#5-bug-fixes-and-hot-fixes) |
| Use the terminal instead of the GUI | [7. Command-line equivalents](#7-command-line-equivalents) |
| See what a run is doing | [8. Where to see execution](#8-where-to-see-execution) |
| Try it cheaply | [9. Test runs and proofs of concept](#9-test-runs-and-proofs-of-concept) |
| Fix a problem | [10. Troubleshooting](#10-troubleshooting) |

## 1. One-time setup

### 1.1 Python and the platform packages

On a new machine, install Python 3.13 and create the virtual environment every command in this manual uses:

```powershell
winget install --id Python.Python.3.13 --exact
```

```powershell
py -3.13 -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 1.2 Settings file (`.env`)

```powershell
Copy-Item .env.example .env; notepad .env
```

Fill in:

| Setting | What it is |
|---|---|
| `ANTHROPIC_API_KEY` | The LLM key. Every profile in `config/llm.yaml` uses Anthropic by default, so this is the only key needed. Other vendors: `OPENAI_API_KEY`, `GEMINI_API_KEY` and `config/llm.yaml` (see [llm-gateway.md](llm-gateway.md)). |
| `LANGFLOW_SUPERUSER` / `LANGFLOW_SUPERUSER_PASSWORD` | The local Langflow admin account. You sign in with it, and the platform commands sign in with it too. |
| `LANGFLOW_AUTO_LOGIN=False` | Auto-login is off on purpose, so Langflow asks for a sign-in. To use auto-login on this machine only, set it to `True` and remove the two lines above. |

`.env` is git-ignored. Settings refer to keys by name only; flows, logs and run records never contain the values.

### 1.3 Prerequisites

Check what is installed, get the PowerShell steps for what is missing, or let the platform install it:

```powershell
.\.venv\Scripts\python.exe -m platform_core.prereqs --mode check --phase all
```

```powershell
.\.venv\Scripts\python.exe -m platform_core.prereqs --mode manual --phase all --out prereqs.md
```

```powershell
.\.venv\Scripts\python.exe -m platform_core.prereqs --mode auto --phase all
```

| Mode | Does |
|---|---|
| `check` | Lists each item as ok or missing, with the version found (older than the minimum counts as missing). |
| `manual` | The same list plus the PowerShell command and steps for each missing item. `--out` also writes it to a Markdown file. |
| `auto` | Installs the missing items one by one (winget, PyPI tools, Docker image pulls, copying `.env.example`, creating folders, starting Docker Desktop), then checks again. It asks first unless you add `--yes`. |

`--phase` picks how far you plan to go; each phase includes the ones before it:

| Phase | Items |
|---|---|
| `design` | Python 3.13, the platform packages (`.venv`), `.env`, an LLM key, Git (all required); the Langflow sign-in (reported only) |
| `build` | Git name and email |
| `delivery` | GitHub CLI and its sign-in, WSL 2, Docker Desktop and its engine running, bandit, semgrep, gitleaks, trivy, k6, the OWASP ZAP image |
| `release` | Terraform 1.9 or later, the Terraform state folder, tflint, checkov, actionlint, act |

Keys, accounts and sign-ins (`gh auth login`, Langflow), and anything that needs an administrator or a restart (Docker Desktop,
WSL) are never installed automatically. They always come back as manual steps. The checks read environment variable names
only, never their values. The full list is in `config/prerequisites.yaml`.

The same choice is in the Langflow GUI: Run Settings → **Prerequisites setup** (see [3.2](#32-run-settings)).

### 1.4 Scanners and checkers

The delivery and release stages use scanners and checkers. This script installs them and can be run again at any time:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-tools.ps1
```

`-Check` only reports. `-Only zap` pulls the OWASP ZAP image once Docker Desktop is running. Open a new terminal afterwards so
that PATH includes the new tools.

### 1.5 Preflight (optional)

```powershell
.\.venv\Scripts\python.exe -m platform_core.preflight
```

Add `--release` before a release to also require the local deployment items (Terraform 1.9+, Docker in Linux containers mode,
the Docker engine endpoint, the state folder), or `--offline` to skip the LLM key and Langflow checks.

## 2. Start the services

### 2.1 Langflow

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-langflow.ps1
```

- Keep this window open; Ctrl+C stops Langflow.
- The script sets `PYTHONPATH` so Langflow can load the platform nodes, and reads `.env`.
- It refuses to start a second copy when port 7860 is already in use. Two copies on one database are unsafe, and Langflow would
  otherwise move to port 7861 without saying so.

Open http://127.0.0.1:7860 and sign in with `LANGFLOW_SUPERUSER` and its password.

### 2.2 The flows (loaded automatically)

The five platform flows are files in `workflows\langflow` (**agentic-delivery-pipeline** and **agentic-bug-fix**, the GUI
pipelines, plus agentic-task, agentic-stage-gate and agentic-budget-gate, used by the command-line phases). `.env` points
Langflow at that folder (`LANGFLOW_LOAD_FLOWS_PATH`), so it loads them **every time it starts**; with
`LANGFLOW_LOAD_FLOWS_OVERWRITE_ON_NAME_MATCH=True` a flow of the same name is replaced by its file (its id stays the same).

To update a Langflow that is already running, without a restart, upload them in a second terminal:

```powershell
.\.venv\Scripts\python.exe -m platform_core.langflow.setup
```

The files are generated from the code, not edited by hand: after changing a flow or a node, write them again with
`python -m platform_core.langflow.setup --export-only` (Langflow need not be running) and commit them. A test fails when they
are out of date.

**The flows open locked (read-only).** Looking at a flow changes nothing, so Langflow no longer asks to save when you leave
or close it. To change something on the canvas, such as the Run Settings fields, click **Unlock flow** (the lock button in the
canvas toolbar) or turn off **Lock Flow** in the flow's settings. Changes saved on the canvas last until the next Langflow
start, which loads the files again; set `LANGFLOW_LOAD_FLOWS_OVERWRITE_ON_NAME_MATCH=False` in `.env` to keep them instead.

### 2.3 Approval Inbox

```powershell
.\.venv\Scripts\python.exe -m platform_core.inbox
```

Open http://127.0.0.1:7870. You need it from Build on (the build, delivery and release phases ask for their stage decisions
there), to edit the stack and skills at G-STACK, and to follow tokens and cost in its side bar. Options: `--port`, `--runs`.

## 3. Run the delivery pipeline in Langflow

### 3.1 The flow

Open **agentic-delivery-pipeline**. The canvas runs:

Chat Input (the need) → **Run Settings** → **P Prerequisites** → S1 Intake → **G-INTAKE** → S2 URS → **G-URS** → S3 Requirements
→ **G-REQ** → S3b Stack & skills → **G-STACK** → S3c Logo & brand → **G-BRAND** → S4 Architecture → **G-ARCH** → S5 Plan →
**G-PLAN** → Build → Deliver → **G-MERGE** → Release → Run Summary

Each **G-…** node is a gate: the run pauses there until a person decides.

### 3.2 Run Settings

Click the **Run Settings** node and fill in its fields before you start. The flow opens locked: click **Unlock flow** (the
lock button in the canvas toolbar) first.

| Field | What to enter |
|---|---|
| Need | Leave empty: the text you type in the Playground is used. |
| Run ID | Leave empty for a new run (an ID like `run-20261128-101500` is made). To continue a run after Request Changes or Stop, enter the same Run ID. |
| Work type | `new_development` (default), `enhancement`, `bug_fix` or `hot_fix` (use the bug-fix flow for the last two). |
| Repository | The target project folder, for example `D:\GIT\leave-app`, created for new development. Left empty for new development, the app is created in `runs\<run-id>\app` (Run Settings says so). An enhancement, bug fix or hot fix changes an existing product, so the run stops at once until it is set. When you continue a run with the field empty, the repository it already used is kept. |
| Repository layout | Where the code, tests, packaging files and documents go in that repository: **Auto** (default: the repository's own `.agentic/layout.yaml`, else detected from its folders, else the platform default), **Platform default** (`backend/app/`, `frontend/`, `tests/`) or **Modular monorepo** (`modules/<m>/src/<m>/`, `apps/api`, `apps/web/features`). The repository's own layout file always wins. A continuing run keeps the layout it started with. See [3.9](#39-repository-layout-profiles). |
| Logo and brand | **None** (default: S3c passes through, no logo files), **Auto: generate 4 concepts to choose from** (the brand designer makes 4 logo and brand concepts; you choose one on the run page) or **Manual: use my logo files** (your own files). See [3.7](#37-g-brand-logo-and-brand). |
| Brand files location | Manual only: the folder (or one file) with your logo, icons, fonts or brand guide, for example `D:\Brand\acme`. You can leave it empty and enter it on the run page at G-BRAND instead. |
| Build budget (USD) | The spending limit for the build phase (default 10). |
| Prerequisites setup | *Check only* (default), *Auto install* or *Manual steps*, as in [1.3](#13-prerequisites). The run stops at P only when a design item is missing; later-phase items are listed for later. |
| Application type, domain, compliance and stack | See below. |
| Runs folder (advanced) | Where run records go. Empty (the default): `runs\` in the platform repository. |

**Application type** comes first and decides which groups below it are shown:

| Application type | Groups added | Groups hidden |
|---|---|---|
| Web application (default) | — | — |
| Enterprise application | Enterprise needs (pick any): single sign-on, roles and permissions (RBAC / ABAC), audit log, multi-tenancy, microservices, message bus, API gateway, ERP / CRM connectors, high availability and backups, observability | — |
| Desktop application (experimental) | Desktop UI toolkit (Electron, Tauri, WPF / WinUI 3, .NET MAUI, PySide6, JavaFX) and desktop packaging (MSIX, MSI, portable zip, installers for all three OSes). The backend list adds "No server: logic inside the desktop app". | UI framework, styling, cache, runtime |
| Mobile app (experimental) | Mobile framework (React Native, Flutter, .NET MAUI, native Kotlin + Swift) | UI framework, styling |
| API / backend service only | — | UI framework, styling |

When you change the application type, a choice that does not exist for the new type goes back to its default. Hidden groups are
not applied, and their lines are removed from the stack the agents receive (a desktop app gets no web frontend and no container
runtime). If you pick "Other" and describe the type, the web groups are shown.

**Business domain and compliance** shape the URS and requirements from S2 onwards:

- Business domain: one of 33 industries, from banking, insurance and healthcare to an AI aggregator (default: general).
- Compliance (pick any): GDPR, DPDP, CCPA, HIPAA, PCI DSS, SOC 2, ISO 27001, SOX, KYC / AML, PSD2, RBI guidelines, GLBA,
  FERPA / COPPA, WCAG 2.2 AA, EU AI Act, 21 CFR Part 11, NIST.

**Stack groups** (defaults in brackets):

| Group | Options |
|---|---|
| UI framework [vanilla JS] | HTML, CSS and vanilla JavaScript; React + Vite; Next.js; Angular; Vue; Svelte; server-rendered templates + htmx |
| Styling [plain CSS] | Plain CSS, Tailwind, Bootstrap, Material |
| Backend [FastAPI] | FastAPI, Django, Flask, Node.js + Express, NestJS, Spring Boot, .NET, Go (+ "No server" for desktop) |
| API style [REST] | REST (OpenAPI), GraphQL, gRPC with a REST gateway |
| Database [PostgreSQL] | PostgreSQL, MySQL, MariaDB, SQL Server, MongoDB, and local storage: SQLite file (the default local option), CSV files, JSON files, binary MessagePack files |
| Cache / queue (pick any) | Redis cache, background jobs |
| Sign-in [session] | Session cookie, JWT, OAuth / OpenID Connect, API keys, no sign-in |
| Integrations (pick any) | Stripe, Razorpay, PayPal, SendGrid, Amazon SES, SMTP, Twilio, MSG91, Google Maps, Mapbox, S3, Azure Blob, Firebase push, an LLM API |
| Extra tests (pick any) | Playwright, Cypress, axe accessibility checks, Pact, k6 |
| Runtime [Docker Compose] | Docker Compose; Docker Compose lightweight (low-end laptop or desktop); no Docker, run directly with Python (very low-end machine, experimental); Kubernetes |

**Auto and Other.** Every group except the application type starts with **Auto**. For domain, compliance, integrations, extra
tests and cache, Auto lets the agents decide from the need and state what they assumed. In the other groups Auto takes the
recommended option, and the architect may propose another one as a decision you can accept at G-STACK. Every group ends with
**Other (describe)**: picking it shows a text box where you describe your choice (up to 300 characters).

**Experimental** options are marked as such. The agents get instructions for them, but some automated checks or the test run
(pytest, Docker) may not cover them yet. The run says so when it starts and at G-STACK.

A new run applies these choices. A run you continue keeps what was chosen or edited at G-STACK.

### 3.3 Start the run

1. Open the **Playground** (top right of the editor).
2. Type the need in plain English, for example "Employees request leave; managers approve or reject; HR sees balances", and
   send it.
3. The run's messages are kept in a Playground session named after the Run ID. Pick it in the left-hand list to come back to a
   run later.

### 3.4 What the Playground shows

| When | What you see |
|---|---|
| Run Settings | New or continuing run, the run folder, the **repository layout** and why it was chosen (for example "Repository layout: modular-monorepo (detected in the repository (modules/\*/src/, apps/api/src/)) — backend: modules/{module}/src/{package}/; …"), the chosen domain and stack, any experimental choices, the overall progress bar and the **run plan** (every stage, its gate and its status). A continuing run also shows the lineage and the tokens and cost table. |
| P Prerequisites | How many items are in place and which are missing; with *Auto install*, each install as it happens; with *Manual steps*, the commands. |
| Each stage | "running…" with the overall progress bar, then a **progress bar per agent call** (for example `S2 URS ▓▓▓▓▓▓░░░░ 60% · urs-writing done`, "attempt 2" on a retry), then the **stage output** as a readable document (intake, URS table, requirements, stack and skills, architecture, the complete build plan) with the stage's tokens. |
| After each approval | The **lineage**: which approved output came from which stage, its fingerprint, what it was built on, and who approved it, in which round and when. |
| Gate card | The stage, a short summary, tokens and cost, what to review, where the documents are, and the decision buttons. |
| Run Summary | Progress, run plan, lineage, tokens and cost per stage with the total, and the documents. |

The Playground column is narrow and cannot draw diagrams, so there each diagram is shown as a short list (groups, boxes and
arrows; tables and their fields) and a wide table as one block per row. Each stage result ends with **Full output with
diagrams**, which opens the run page: Langflow with the outputs and approvals in a side bar ([6.1](#61-run-page-langflow-with-outputs-approvals-and-live-messages)).

The same tokens, cost and progress per run are in the right-hand side bar of the Approval Inbox. People without editor access
can follow a run through Langflow's **Share → Shareable Playground**.

### 3.5 Decide at a gate

| Button | What happens |
|---|---|
| **Approve** | The approval is recorded and the next stage starts. |
| **Request Changes** | Your comment is kept as feedback. The stage is reworked the next time the flow runs with this Run ID. |
| **Rerun** | The same, and the flow starts again now in the same session: approved stages pass through and this stage is redone. |
| **Restart** | A fresh run `<run-id>-r2` with the same need and settings starts now, from S1. |
| **Stop** | Nothing more runs and no decision is recorded. The next run with this Run ID shows the same review again without redoing the stage. |
| **Reject** | The run is rejected. |

- A card that shows only "✓ Approve" (or another single choice) records a decision already made. A gate that is waiting shows all
  its buttons.
- At G-URS, approving with open questions accepts the author's assumptions; each question is recorded as "not answered at G-URS".
- To continue a run later, enter its Run ID in Run Settings and send the need again. Approved stages pass through without
  calling the model again.
- Extra decision data (answers to open questions, a reviewer name) can be sent through the API; see
  [gui-pipeline.md → Decision details](gui-pipeline.md#decision-details).

### 3.6 G-STACK: review the stack and skills

S3b shows the stack and every skill (with its version) that the later stages will use. Before approving G-STACK you can change
them in the Approval Inbox → **Stack & skills** (`http://127.0.0.1:7870/skills?run=<run-id>`, linked from the card):

- the application type, domain, compliance and stack as radio buttons and checkboxes (the groups follow the application type;
  "Other" opens a text box), then **Apply domain and stack choices**;
- the text of every SKILL.md: **Save for this run** changes this run only; **Save to catalog (all runs)** changes every future run,
  bumps the skill's version and updates every agent that uses it; **Revert to catalog** undoes a run edit.

Every change is logged in `runs/<run-id>/overrides/edits.jsonl`. When you approve G-STACK, what you approved is frozen
(`stack_and_skills_approved`, `docs/stack-and-skills.md` in the run folder) and the architect and every later agent use it.

The page and the S3b document also show the run's **repository layout** (its name, where it came from and the code folder of
each kind of component). It is read only here: it was decided when the run started ([3.9](#39-repository-layout-profiles)).

### 3.7 G-BRAND: logo and brand

S3c Logo & brand runs after G-STACK and before the architecture. What it does depends on Run Settings → **Logo and brand**:

| Setting | S3c | At G-BRAND |
|---|---|---|
| **None** (default) | passes through; nothing is made or committed | nothing to decide; the run goes on to S4 |
| **Auto** | the brand designer (A22, skill `brand-identity`) makes **4 concepts**, each with a logo (mark and wordmark), a mark, a favicon (all SVG), a color palette, two fonts and a tagline. Automated checks (safe SVG, sizes, square mark and favicon, text contrast of at least 4.5:1, four different concepts) send the concepts back with the problems if they fail (then E2). | choose one concept on the run page, then Approve |
| **Manual** | your own files from **Brand files location** are checked and listed with previews | check the files (or enter another location on the run page), then Approve |

**Auto: choose, then approve.**

1. Open the run page (**Full output with diagrams** under the S3c result) → **Outputs** → **S3c Logo & brand**. Each of the 4
   concepts is shown with its logo, mark, favicon, palette and tagline, and a **Choose** button.
2. Click **Choose** on the concept you want. It is marked *Chosen* (you can change your mind until you approve).
3. Approve **G-BRAND** on the canvas (Playground card). Approving without a choice is refused with "G-BRAND: no concept chosen";
   choose one, run the flow again with the same Run ID and approve.

**Request Changes** with a comment (for example "warmer colors, no gradients") designs **4 new concepts** with your comment.
The earlier choice is cleared, because concept 2 of the new set is not the concept 2 you picked: choose again before you approve.

**Manual: your own files.** Enter the folder (or one file) in Run Settings → **Brand files location**, or in the location box on
the run page (Outputs → S3c Logo & brand), where the files are checked at once; a location entered there wins over Run
Settings. A folder is searched with its subfolders. The checks:

| Check | Rule |
|---|---|
| Types | images (`svg`, `png`, `jpg`, `jpeg`, `webp`, `gif`, `ico`), fonts (`ttf`, `otf`, `woff`, `woff2`) and documents (`pdf`, `md`, `txt`); at least one image |
| Sizes | at most 5 MB per file and 25 MB together |
| Safe SVG | well-formed, with a `viewBox`; no scripts, event handlers, external links or stylesheets, embedded HTML or entity declarations |
| Hidden files and links | files and folders whose name starts with `.` and symbolic links are not taken |
| Limits | a location with more than 200 files (for example a whole drive or home folder) is refused as "location too large"; pick the brand folder itself |

Problems are listed on the run page and on the card; fix the files or enter another location. Approving G-BRAND while the
location is empty or has problems is refused with the reason. Documents (`pdf`, `md`, `txt`) are listed separately: they are
committed into the brand folder too, which a web app may serve publicly, so check they hold nothing private. When you approve
G-BRAND, the checked files are copied into the run folder (`runs/<run-id>/brand/`), and Build commits that copy, so later
changes in your folder do not change what is committed.

**Where the brand goes.** On approval the choice is recorded (`brand_approved`, and `docs/brand.md` in the run folder). At the
start of Build the files are committed on the topic branch into the layout's brand folder:

| Layout | Brand folder |
|---|---|
| Platform default (`python-web-v1`) | `frontend/brand/` |
| Modular monorepo (`modular-monorepo`) | `apps/web/public/brand/` |

Auto commits `logo.svg`, `logo-mark.svg`, `favicon.svg`, `tokens.css` (the palette and fonts as CSS variables), `brand.md` and
`brand.json`; Manual commits your checked files. The UX (S6) and UI (S9) agents are then given the palette, the fonts, the
tagline and the paths of the logo files, so the screens use them. If the files could not be committed (for example the
repository had uncommitted changes), the agents are not told about them. Details: [stages/brand.md](stages/brand.md).

### 3.8 From Build on

1. Docker Desktop must be running from Deliver on. The code goes to the **Repository** from Run Settings, or for new
   development without one to a new folder `D:\GIT\agentic-apps\<run-id>` next to the platform (set `AGENTIC_APPS_DIR` in `.env`
   to change it; the Build message says where). It is kept outside the platform folder so the application's tests and checks
   never pick up the platform's own settings; a new application gets its own `pytest.ini`.
2. Approve G-PLAN. The Build node runs the build tasks in parallel; their own gates (G-UX, G-BE, G-MW, G-UI, G-TESTS …) are
   answered in the run page's side bar (**Approvals**) or the Approval Inbox, not on the canvas. Each one is announced in the
   Playground chat when it opens (what to check, the options, a link to the Approvals tab) and again when it is decided; the
   same holds for Deliver, Release and the budget gate E1. (A phase can have several gates open at once and keeps the chat
   busy while it runs, so the decision itself is made on the run page, not by typing in the chat.)
3. Deliver reviews, tests, packages and runs the product locally, then prepares the pull request. Its gates are in the Inbox too.
   The GUI never pushes: push the topic branch and open the pull request yourself, or merge the topic branch locally.
   - **Bug-fix agent.** When the tests fail (S12), or the application does not start or answer in the local run (S14), the
     bug-fix agent (A14 finds the cause and the files, A5/A7 change only those files) works in up to 3 rounds; a round is kept
     only if fewer things fail and nothing new breaks. Test fixes are merged when you approve **G-TESTRUN**; a local-run fix
     is merged as soon as the application runs, and **G-LOCAL** lists it. A busy port or a stopped Docker is reported, not
     "fixed": free it and **Resume**.
   - **G-TESTRUN while tests still fail** has no Approve: **Request changes** runs more bug-fix rounds with your comment (say
     what to look at), **Send back to Build** rebuilds components, **Reject** stops.
   - **Send back to Build** (G-REVIEW and G-TESTRUN): name the build tasks to redo (the card suggests the ones whose files
     have the problems). Those tasks run again with your comment and the problems as feedback, their gates (G-BE, …) are asked
     again, then Deliver starts over. It costs as much as building those components again; at most 2 times per Deliver
     (`max_send_backs` in `config/orchestration.yaml`).
   - The same failure is not retried blindly: a task that would fail the same way again (tests, Docker, a critical security
     finding) fails at once with the reason.
4. Merge the pull request (or the topic branch) into `development`, then approve **G-MERGE** in the Playground.
5. Release plans the infrastructure (Terraform, local Docker by default) and the CI/CD pipeline; its gates (G-DELIVERY, G-INFRA,
   G-CICD, G-APPLY) are in the Inbox.

### 3.9 Repository layout profiles

A **repository layout profile** says where everything goes in the target repository: the folder of each kind of component
(backend, integration, middleware, frontend, worker), its tests, UX specs, migrations and contract tests, the application entry and its
shell, the packaging files, the infrastructure folder, whether CI/CD workflows may be written, where the run's documents
are published, the brand folder, whether project memory is committed, the topic branch name and whether modules may import each
other. Every stage reads its paths from the run's layout instead of fixed folders. The profiles are files in
`patterns/layouts/` (checked against `contracts/layout.schema.json`).

| | Platform default (`python-web-v1`) | Modular monorepo (`modular-monorepo`, e.g. AIMosaic, ADR-0001) |
|---|---|---|
| Backend and integrations | `backend/app/<module>/`, `backend/app/integrations/<name>/` | one module each: `modules/<m>/src/<m>/` (`api/router.py`, `service/`, `domain/`, `repository/`, `adapters/`) |
| Middleware | `backend/app/middleware/` | `apps/api/src/api/middleware/` |
| Workers (background jobs; no build tasks of their own) | `backend/app/<path>/` (as before layouts) | `apps/workers/<w>/src/` (tests in `apps/workers/<w>/tests/`) |
| Frontend | `frontend/` (UX specs in `docs/ux/<component>/`) | `apps/web/features/<f>/src/` (UX specs in `apps/web/features/<f>/docs/ux/`) |
| Application entry | named by the architect (default `backend.app.main:app`) | fixed: `apps/api/src/api/main.py` (`api.main:app`) with `routers/` and `health.py`, written by the backend component that owns it |
| Tests | `tests/<component>/` | `modules/<m>/tests/unit/` and `boundary/`, `apps/api/tests/`, cross-module `tests/contract/<m>/` |
| Migrations | `<component folder>/migrations/` | `db/migrations/<m>/` |
| Packaging | `Dockerfile`, `compose.yaml`, `requirements.txt`, `.env.example`, `RELEASE_NOTES.md` at the root | `infra/docker/api.Dockerfile`, `infra/local/compose.yaml`, `apps/api/requirements.txt`, `config/env/api/.env.example`, `docs/releases/RELEASE_NOTES.md` |
| Infrastructure and CI/CD | `infra/`; workflows in `.github/workflows/` | `infra/terraform/envs/local/`; `.github/` is never changed (CI/CD is not offered at G-DELIVERY) |
| Run documents in the repository | `docs/` (`docs/agentic/` when the project already has its own copy) | not published: they stay in `runs/<run-id>/docs/` |
| Logo and brand ([3.7](#37-g-brand-logo-and-brand)) | `frontend/brand/` | `apps/web/public/brand/` |
| Project memory | `.agentic/memory/` and `.agentic/layout.yaml` committed on the topic branch after every phase | not committed (`memory: false`): the repository keeps product code only; the run's records stay in `runs/<run-id>/` |
| Topic branch | from `config/git.yaml`: `feature/<name>`, `bug_fix/<name>`, `hot_fix/<name>` | `agent/<run-id>` for every work type (`git: {topic: "agent/{run_id}"}`) |
| Modules importing each other | allowed | not allowed (`isolate_modules: true`): a backend or integration component may not import another component's package (check K12); modules talk through their APIs and contracts |

**Which layout a run uses.** It is decided once, when the run starts (Run Settings), saved as
`runs/<run-id>/overrides/layout.yaml`, and kept for the whole run (Resume and Start fresh keep it too; to change it, start a new
run). In this order:

1. the repository's own `.agentic/layout.yaml`, when it has one (it wins over the dropdown);
2. the profile picked in Run Settings → **Repository layout**;
3. **Auto**: a profile whose `detect` folders are all in the repository (its git files, or the files on disk when it is not a
   git repository yet): `modules/*/src/` and `apps/api/src/` → modular monorepo;
4. the platform default, `python-web-v1` (also for a new, empty folder).

Run Settings says which one and why, and the **Where the outputs are** table lists that layout's folders (with a *Repository
layout* row when it is not the default). The approved architecture keeps a copy of the layout it was designed with.

**A repository's own layout file.** Put `.agentic/layout.yaml` in the target repository: `extends: <profile>` plus only what
differs (mappings are merged key by key, lists and values replace), or a whole profile without `extends` (merged onto the
platform default). For example:

```yaml
extends: modular-monorepo
name: aimosaic
docs: {root: docs/agentic-runs/, fallback: null}   # publish the run documents here
packaging: {release_notes: CHANGELOG.md}
```

A file that does not match the schema stops Run Settings with the problems listed. Every folder and file in it must stay inside
the repository: an absolute path, a drive letter or a `..` part is refused, and the brand files are never written outside the
repository.

**What the layout changes, stage by stage**

| Stage | What follows the layout |
|---|---|
| Run Settings | the layout is resolved and saved with the run; the start message and the output map show it |
| S3b / G-STACK | shown with the stack (read only) |
| S3c / G-BRAND | the approved logo and brand files are committed into the layout's `brand_dir` at the start of Build |
| S4 Architecture | the architect gets the allowed folder per kind of component and the application entry; each component's `module_path` must match its kind (checks A05, A12) |
| S5 Plan and Build | each task writes only in its component's folders (code, tests, UX, migrations, contract tests: `task_context.layout`); the owner of a fixed entry also writes the app shell; with `isolate_modules` a component that imports another component's package fails K12 |
| Deliver | pytest runs the layout's test folders with its `pythonpath`; the packaging files go where the layout says |
| Release | Terraform in the layout's infrastructure folder; CI/CD workflows only when the layout allows them |
| Documents | the approved documents are committed into `docs.root` (the project's own copies are never overwritten: `docs.fallback`, or not copied when there is none); nothing is published when `docs.root` is empty |
| Memory and branches | project memory is committed after each phase unless `memory: false`; the topic branch is `git.topic` when the layout sets it, else the name from `config/git.yaml` |

## 4. What the run writes

Every run says where its outputs are: Run Settings, each stage's Document node, the Run Summary and the run page's Overview show a
**Where the outputs are** table with that run's own paths.

| Where | What |
|---|---|
| `runs/<run-id>/` | The run's state, hashed artifacts, approvals, gate decisions, logs, and `docs/` (URS, requirements, stack and skills, logo and brand, architecture, plan) |
| `runs/<run-id>/overrides/` | This run's stack choices (`choices.json`, `stack.yaml`), its repository layout (`layout.yaml`, with where it came from), edited skills and the change log |
| `runs/ledger.jsonl` | Every LLM call with tokens and cost (the source of the tokens and cost tables). Build, Deliver, Release and Fix log their calls as `<run-id>-build`, `-delivery`, `-release`, `-fix`; the tables count them with the run. |
| Target repository | The code on a topic branch (`feature/…`, `bug_fix/…`, `hot_fix/…`; `agent/<run-id>` in the modular monorepo layout) in the folders of the run's repository layout ([3.9](#39-repository-layout-profiles)), the approved logo and brand files in the layout's brand folder ([3.7](#37-g-brand-logo-and-brand)), the project memory in `.agentic/memory/` (not in the modular monorepo layout), and the approved documents in the layout's documents folder, `docs/` by default (committed on the topic branch before Build and after Deliver, so they go into the pull request; a document the repository already has and the platform did not write is never overwritten, the run's copy goes to `docs/agentic/`). The modular monorepo layout publishes no run documents: they stay in `runs/<run-id>/docs/`. |

## 5. Bug fixes and hot fixes

Open **agentic-bug-fix**. In Run Settings set **Work type** to `bug_fix` (or `hot_fix` for a fix from `main`) and the
**Repository**. In the Playground, describe the bug. The flow runs:

Chat Input (the bug report) → Run Settings → P Prerequisites → S1 Intake → **G-INTAKE** → S2b Bug investigation (a failing test
first, then the root cause) → **G-BUG** → S7b Scoped fix → **G-FIX** → Deliver → Run Summary

## 6. Approval Inbox

http://127.0.0.1:7870 lists every waiting gate of every run, grouped by run. Each card shows the gate, the stage, the round, links
to the artifacts (JSON) and the inputs that gate needs: answers to open questions, provider approvals at G-ARCH, the scope at
G-DELIVERY, a new budget at G-PLAN, work-type corrections at G-INTAKE, waivers at G-REVIEW, a reason for E6. Enter your name in
*Reviewer* once; it is remembered in this browser.

The right-hand side bar lists the latest runs: overall progress, each stage's status, and tokens (input / output) and cost per
stage with the total. `/skills?run=<run-id>` is the Stack & skills editor ([3.6](#36-g-stack-review-the-stack-and-skills)).

The Inbox only listens on 127.0.0.1.

### 6.1 Run page: Langflow with outputs, approvals and live messages

`http://127.0.0.1:7870/outputs?run=<run-id>` (**Outputs →** on each run in the Inbox side bar; also linked from Run Settings and
every stage result in the Playground) puts everything about a run in one window:

- **Langflow** (the run's flow: canvas and Playground) fills the page. Sign in to Langflow inside it if it asks.
- A **side bar** on the right with three tabs:
  - **Outputs**: the run's progress, then **Overview** (run plan, where the outputs are, lineage, tokens and cost),
    **P Prerequisites** and each stage. A stage shows **in progress** (blue, pulsing) while it runs, **waiting** at its gate,
    **failed** with the error, **stopped**, or **done**; Build, Deliver and Release also show how many of their tasks are done
    (for example "12 of 13 tasks, waiting at G-TESTS"). Click a stage to read its full document: the diagrams are drawn and
    tables use the full width. Leave **Follow the run** ticked to jump to each new output as stages finish.
  - **Approvals**: the run's progress, stages, tokens and cost, and every gate of this run waiting for a decision, with the same
    inputs and buttons as the Approval Inbox. A number on the tab shows how many are waiting.
  - **Live**: the run's Playground messages, updated every few seconds and scrolled to the newest. Use it when the run was
    started by **Resume**, **Start fresh**, a gate's Rerun / Restart or a script: the Playground itself only updates live for
    runs started in it.
- **Stop**, **Resume** and **Start fresh** in the header ([6.2](#62-stop-resume-or-start-fresh-at-any-time)).
- **Hide side bar** (top right, or ✕ in the side bar) gives Langflow the whole width; **Show side bar** or the
  **Outputs · Approvals** tab on the right edge brings it back. Drag the divider to resize it. Both are remembered in this browser.
- `…/outputs?run=<run-id>&tab=approvals` (or `&tab=live`) opens on that tab; the Build, Deliver and Release messages link to the
  Approvals tab.

The page refreshes every 4 seconds. It needs internet for its Markdown and diagram libraries (cdn.jsdelivr.net); without it the
documents are shown as plain text.

### 6.2 Stop, resume or start fresh at any time

On the run page header, on each run card in the Approval Inbox side bar, or from a terminal:

| Action | What happens |
|---|---|
| **Stop** | The run stops now. A running phase (Build, Deliver, Release, Fix) cancels its running tasks and starts nothing new; a design stage stops before it starts; the Langflow job is cancelled. Nothing is approved or rejected, and finished tasks, approvals and spend are kept. |
| **Resume** | The flow runs again with the same Run ID, in the same Playground session. Approved stages pass through; a phase skips the tasks it finished and the stage gates already approved, and runs only what is left. Gates the stopped run left waiting in the Inbox are replaced by the resumed run's own requests. Resume refuses while the run is still running (stop it first, or decide the gate it waits at). |
| **Start fresh** | A new run `<run-id>-r2` (then `-r3`, …) from S1 with the same need, settings, and Stack & skills choices; new development gets its own app folder. |

```powershell
.\.venv\Scripts\python.exe -m platform_core.run_control stop --run-id poc-0003 --by me
```

```powershell
.\.venv\Scripts\python.exe -m platform_core.run_control resume --run-id poc-0003 --by me
```

```powershell
.\.venv\Scripts\python.exe -m platform_core.run_control fresh --run-id poc-0003 --by me
```

Resume also works after Langflow or the computer was restarted: everything a phase finished is in the run's records, so it is
not done (or paid for) again.

### 6.3 Edit before approving; fix and retry after a failure

**Edit and approve** (S1 Intake, S2 URS, S3 Requirements, S4 Architecture, S5 Plan). While a stage waits at its gate, its section
on the run page has **Edit**. It opens the stage's output: the structured data the next stages read, as JSON. **Save** keeps
your edit only if it passes the same contract and automated checks the agents' output must pass (the problems are listed if
not). Then **Approve** at the gate in the Playground continues with your version. For runs started by Resume or Start fresh,
**Save and approve** also approves the gate. Langflow cannot approve a run you started by typing in the Playground from
outside, so there the last click is on the canvas.

**Fix and retry.** When a design stage fails (its checks still object after the agents' retries, or an agent call fails), the
flow no longer ends with an error: the stage waits at its gate with the error, and its section on the run page shows the
problems of the last attempt. Choose one:

| Option | Where | What happens |
|---|---|---|
| **Fix with agent** | Run page | The fixer agent (A23) gets the last attempt, the problems and your optional comment, and returns a corrected output; it is kept only when it passes the checks (up to 2 tries, one LLM call each). Then Approve at the gate. **Fix with agent and approve** does both for API-started runs. |
| **Edit by hand** | Run page | Correct the last attempt yourself; **Save** checks it. Then Approve at the gate. |
| **Rerun** | Gate (canvas) | The stage's own agents start again, with the error as guidance; **Request Changes** adds your comment. |
| Stop / Restart / Reject | Gate (canvas) | As for any gate. |

Approve at a failed gate works only after a fix passed the checks; if you click it earlier, the flow stops with a message, and
running the flow again with the same Run ID shows the fixed output at the gate (it is not redone). A stage that failed before it
produced any output (for example the model provider refused) can only be rerun.

## 7. Command-line equivalents

Every gate is asked in the terminal; add `--gates inbox` to answer in the Approval Inbox instead.

| Step | Command |
|---|---|
| Design (S1–S5) | `.\.venv\Scripts\python.exe -m platform_core.pipeline --need "..." --run-id run-0001` |
| Build | `.\.venv\Scripts\python.exe -m platform_core.phases build --run-id run-0001 --repo D:\GIT\leave-app` |
| Deliver | `.\.venv\Scripts\python.exe -m platform_core.phases deliver --run-id run-0001 --repo D:\GIT\leave-app` |
| Release (after merging into `development`) | `.\.venv\Scripts\python.exe -m platform_core.phases release --run-id run-0001 --repo D:\GIT\leave-app` |
| Enhancement | `.\.venv\Scripts\python.exe -m platform_core.pipeline --need "..." --run-id run-0002 --work-type enhancement --name <short-name> --repo D:\GIT\leave-app` |
| Bug fix (`--hot` for a hot fix) | `.\.venv\Scripts\python.exe -m platform_core.phases fix --run-id fix-0001 --repo D:\GIT\leave-app --bug "..."`, then `deliver` with the same run ID |

Add `--push` to `deliver` or `release` only when you want branches pushed and pull requests opened. More detail:
[implementation-status.md → Run it end to end](implementation-status.md#run-it-end-to-end).

## 8. Where to see execution

| Place | What it shows |
|---|---|
| Langflow **Playground** | Everything in [3.4](#34-what-the-playground-shows). Pick the session named after the Run ID in the left-hand list. |
| Langflow **Logs** (the pulse-line icon in the editor's left toolbar) | Each node's output or error for the runs of this flow. |
| The canvas | Nodes light up one by one only for runs started from the editor or the Playground. Runs started through the API (scripts, agents) leave the canvas plain; follow them in the Playground session or the Logs. |
| Approval Inbox side bar | Progress, tokens and cost for every run. |
| Approval Inbox run page | Langflow with a side bar: every output with the diagrams drawn, the gates waiting for a decision, and the live Playground messages ([6.1](#61-run-page-langflow-with-outputs-approvals-and-live-messages)). |
| **Document** nodes on the canvas | One above Run Settings and above every stage and phase: select it (or click 🔍 next to its output) to read that stage's full document and where the application's outputs are, inside the flow page. Diagrams show as lists there; they are drawn on the run page. |
| `runs/<run-id>/` | The records and documents of the run ([4](#4-what-the-run-writes)). |

**MCP Server tab.** Each Langflow project has an MCP Server tab that can expose flows as tools to an MCP client such as Claude.
Use **Edit Tools** there to choose which flows are exposed. Do not expose the pipelines: as a tool, a pipeline would stop at its
first gate and wait for a person.

## 9. Test runs and proofs of concept

- **No automatic approval.** There is no setting that approves gates, and nothing is approved by a timeout (ADR-0005). In a proof of concept you approve each
  card yourself, or a helper script or agent approves through Langflow's API: `GET /api/v2/workflows/pending?flow_id=<id>` lists
  waiting gates and `POST /api/v2/workflows/{job_id}/resume` decides one (`platform_core/langflow/client.py`: `pending()` and
  `resume()`). The first proof of concept (run `poc-0001`, a to-do app) was approved this way.
- **Continue instead of starting again.** Run the flow again with the same Run ID: approved stages pass through without new
  model calls, so a fix to one stage does not cost the earlier ones again.
- **Cost.** The design phase S1–S5 of `poc-0001` took 52 model calls and cost $3.74 on the default model. Build, delivery and
  release cost more. Tokens and cost per stage are in the Playground and the Inbox side bar.
- **No cost at all.** Point every agent profile at the offline fake vendor, for example
  `$env:AGENTIC_LLM_PROFILE_AUTHOR="fake:scripted"` (also `_CHECKER`, `_CODER`, `_MECHANICAL`), to exercise Langflow and the
  gates without calling a model. See [orchestration-core.md](orchestration-core.md).
- **Tests.** `.\.venv\Scripts\python.exe -m pytest -q` runs every offline test (no model, no Langflow needed).

## 10. Troubleshooting

| What you see | Cause | Fix |
|---|---|---|
| `No module named 'platform_core'` in Langflow, or Langflow on port 7861 | Langflow was started without the start script (no `PYTHONPATH`), or a second copy was started | Stop every Langflow, then start it with `scripts\start-langflow.ps1` |
| The start script says the port is already in use | Langflow is already running | Use the running one at http://127.0.0.1:7860, or stop it first to restart |
| `auto_login failed: 403 … Auto login is disabled` | A command reached Langflow without the superuser settings | Set `LANGFLOW_SUPERUSER` and `LANGFLOW_SUPERUSER_PASSWORD` in `.env` with `LANGFLOW_AUTO_LOGIN=False`, and run the platform commands from the repository folder (they read `.env`) |
| `login as admin failed` | Wrong password in `.env` | Correct `LANGFLOW_SUPERUSER_PASSWORD` |
| The canvas shows nodes without connections, or an old version of a node | The flows in Langflow are out of date | Run `python -m platform_core.langflow.setup` again and reload the page |
| Langflow asks to save, or shows "Flow saved", although you only looked at a flow | The flows in Langflow are older than the files in `workflows\langflow` | Restart Langflow (it loads the files) or run `python -m platform_core.langflow.setup` |
| The Run Settings fields cannot be changed | The flow is locked | Click **Unlock flow** in the canvas toolbar |
| A change saved on the canvas is gone after a restart | Langflow loads the flow files on every start | Make the change in code and write the files again, or set `LANGFLOW_LOAD_FLOWS_OVERWRITE_ON_NAME_MATCH=False` |
| `the build phase needs a target repository` (runs before this fix) | Repository was empty | Run the flow again with the same Run ID: approved stages pass through and the app is created in `runs\<run-id>\app` (or set Repository first) |
| `… changes an existing product: set Repository …` | An enhancement or fix without its product's folder | Set Repository in Run Settings, then run the flow again with the same Run ID |
| The Playground shows no messages for a run | You are looking at another session | Pick the session named after the Run ID in the Playground's left-hand list |
| A gate card has only "✓ Approve" and clicking does nothing | The gate was already decided; the card is the record | Nothing to do; a waiting gate shows all its buttons |
| The run stops at P Prerequisites | A design item is missing (Python, `.venv`, `.env`, an LLM key, Git) | Set Prerequisites setup to *Manual steps* (or run `platform_core.prereqs --mode manual`) and follow the steps |
| A stage fails after its attempts | An automated check kept failing; the message quotes the statement and what would pass | Read the message in the Playground or Logs, fix the input or the skill, then Rerun the stage |
| Build, Deliver or Release seems to wait forever | Its stage gates are waiting in the Approval Inbox, or a long agent call is still writing (a whole component can take several minutes) | The run page shows the phase **waiting at** a gate (decide it in **Approvals**) or **in progress** with its task count and the last LLM call |
| The Playground does not update while a run goes on | The run was started by Resume, Start fresh, a gate's Rerun / Restart or a script, not in this Playground | The run page says so in a bar over Langflow (**N new messages**): **Open Live tab** shows them as they come, **Reload Langflow** then reopening the Playground shows them there |
| The tests fail in Deliver with `ModuleNotFoundError` for the application | Code and tests disagreed on where the application starts (runs before this fix) | The architecture now names it (`app_entry`, check A12); the backend task that owns it must write it (K10), tests and the Dockerfile use it. Start fresh for an older run |
| A phase spent more than its budget | Spend is counted from the LLM ledger, failed attempts included; a task that is already running finishes its call | The budget gate **E1** opens before anything new starts: raise the budget or stop |
| The computer or Langflow was restarted during a run | The Langflow job is gone; the run's records are not | **Resume** on the run page: finished work is skipped |
| A choice is "not one of … offered for this application type" | The choice belongs to another application type | Pick an option shown for the current application type |
| Run Settings stops with `….agentic/layout.yaml is not a valid layout` | The target repository's own layout file does not match `contracts/layout.schema.json` | Fix the file (the message lists the problems), then run the flow again with the same Run ID |
| G-BRAND approve says `G-BRAND: no concept chosen` | Logo and brand is *Auto* and no concept was chosen on the run page | Run page → Outputs → S3c Logo & brand → **Choose** a concept, then run the flow again with the same Run ID and approve ([3.7](#37-g-brand-logo-and-brand)) |
| G-BRAND approve says `the brand files cannot be used` | Logo and brand is *Manual* and the location is empty or its files fail the checks (type, size, unsafe SVG, too many files) | Fix the files or enter another folder in the location box on the run page, then approve again |
| After Request Changes at G-BRAND no concept is marked *Chosen* | Request Changes made 4 new concepts and cleared the earlier choice | Choose one of the new concepts, then approve |
| A build task fails check K12 (a module imports another module) | The modular monorepo layout keeps modules apart (`isolate_modules: true`) | Call the other module through its API or a shared contract; the build task retries with the problem, then E2 |
| The run builds in the wrong folders (e.g. `backend/app/` in a modular monorepo) | The run started with another layout (Auto found no `modules/*/src/` and `apps/api/src/` yet, or another profile was picked); a run keeps its layout | Start a new run with **Repository layout** set to the right profile, or add `.agentic/layout.yaml` to the repository ([3.9](#39-repository-layout-profiles)) |
| Langflow does not start because `LANGFLOW_LOAD_FLOWS_PATH` (in `.env`) points to a missing folder | The `workflows\langflow` folder is missing | Restore it from the repository (`git checkout -- workflows/langflow`) |

## Related documents

- [gui-pipeline.md](gui-pipeline.md): the GUI pipeline in detail (nodes, choices, Playground, limits)
- [platform-services.md](platform-services.md): Approval Inbox, project memory, configuration, tools, prerequisites
- [implementation-status.md](implementation-status.md): what is built and verified, the run commands, the gaps
- [orchestration-core.md](orchestration-core.md): scheduler, gates, run store and Langflow wiring
- [llm-gateway.md](llm-gateway.md): switching the LLM vendor or key
