# GUI agentic pipeline in Langflow

Two flows on the Langflow canvas run the platform end to end, with every gate as Langflow's native **Human Input** node. For a step-by-step guide (setup, every Run Settings field, troubleshooting) see the [user manual](user-manual.md).

| Flow | Path on the canvas |
|---|---|
| `agentic-delivery-pipeline` | Chat Input (the need) → **Run Settings** → P Prerequisites → S1 Intake → **G-INTAKE** → S2 URS → **G-URS** → S3 Requirements → **G-REQ** → S3b Stack & skills → **G-STACK** → S3c Logo & brand → **G-BRAND** → S4 Architecture → **G-ARCH** → S5 Plan → **G-PLAN** → Build → Deliver → **G-MERGE** → Release → Run Summary |
| `agentic-bug-fix` | Chat Input (the bug report) → **Run Settings** (work type `bug_fix` or `hot_fix`, repository) → P Prerequisites → S1 Intake → **G-INTAKE** → S2b Bug investigation → **G-BUG** → S7b Scoped fix → **G-FIX** → Deliver → Run Summary |

## Stack and skills (Run Settings, S3b, G-STACK)

The skills and the approved stack decide what is built, so they are chosen and reviewed before the architect starts:

- **Run Settings** (canvas node): a dropdown per single choice and a multi-select per multiple choice, from
  `patterns/stack_options.yaml`, in this order:
  - **Application type** first: web, enterprise, desktop, mobile, or API service only. It decides which groups and options below
    are shown (`when: {app_type: [...]}` in the file):

    | Application type | Extra groups | Hidden groups |
    |---|---|---|
    | Web | — | — |
    | Enterprise | Enterprise needs: SSO, RBAC/ABAC, audit log, multi-tenancy, microservices, message bus, API gateway, ERP/CRM connectors, high availability, observability | — |
    | Desktop (experimental) | Desktop UI toolkit (Electron, Tauri, WPF / WinUI 3, .NET MAUI, PySide6, JavaFX), desktop packaging (MSIX, MSI, portable zip, all three OSes); backend can be "No server: logic inside the desktop app" | UI framework, styling, cache, runtime |
    | Mobile (experimental) | Mobile framework (React Native, Flutter, .NET MAUI, native Kotlin + Swift) | UI framework, styling |
    | API service only | — | UI framework, styling |

    A hidden group is not applied and its line is removed from the base stack (a desktop app gets no web frontend or container
    runtime). An application type described under "Other" is shown the web groups.
  - **Business domain** (33 industries, from banking, insurance and healthcare to AI aggregator) and **compliance** (GDPR, DPDP,
    HIPAA, PCI DSS, SOC 2, KYC/AML, EU AI Act …). They shape the URS and requirements from S2 on.
  - **Stack**: UI framework (vanilla JS, React, Next.js, Angular, Vue, Svelte, htmx), styling, backend (FastAPI, Django, Flask,
    Express, NestJS, Spring Boot, .NET, Go), API style (REST, GraphQL, gRPC), database (PostgreSQL, MySQL, MariaDB, SQL Server,
    MongoDB, and local storage: SQLite file (default), CSV, JSON, or binary MessagePack files), cache / queue, sign-in (session,
    JWT, OIDC, API keys, none), integrations (Stripe, Razorpay, PayPal, SendGrid, SES, SMTP, Twilio, MSG91, Google Maps, Mapbox,
    S3, Azure Blob, FCM, LLM API), extra tests (Playwright, Cypress, axe, Pact, k6) and runtime (Docker Compose, a low-end machine
    profile with memory limits, no Docker at all (experimental), Kubernetes).
  - Every group except the application type starts with **Auto**: for domain, compliance, integrations, tests and cache the agents
    decide from the need; elsewhere Auto takes the recommended option and the architect may propose another as a decision. Every
    group ends with **Other (describe)**, which shows a text box (up to 300 characters).

  A new run applies them; a continuing run keeps what was chosen or edited at G-STACK.
- **Prerequisites setup** (Run Settings → stage **P**, before S1): *Check only* reports; *Auto install* installs what is missing
  (winget, PyPI tools, Docker images, folders) item by item; *Manual steps* lists the PowerShell command for each missing item.
  Secrets, accounts, sign-ins and administrator steps (Docker Desktop, WSL) always stay manual. The design items (Python, the
  virtual environment, `.env`, an LLM key) are required; later-phase items are reported.
- **Repository layout** (Run Settings, right after Repository): where the code, tests, packaging and documents go in the target
  repository; see [Repository layout](#repository-layout-run-settings) below.
- **Logo and brand** and **Brand files location** (Run Settings, after Repository layout): *None*, *Auto* (4 generated concepts)
  or *Manual* (your own files); see [Logo and brand](#logo-and-brand-s3c-g-brand) below.
- **S3b Stack & skills** shows the stack, the run's repository layout (read only) and every skill (with version) the later
  stages use; **G-STACK** approves it.
- **Edit on the fly** in the Approval Inbox → *Stack & skills* (`http://127.0.0.1:7870/skills?run=<run-id>`, linked from the card):
  radio buttons and checkboxes for the application type, domain and stack (groups follow the application type, "Other" opens a
  text box), and the text of every SKILL.md. *Save for this run* changes only this run; *Save to
  catalog* changes all future runs (the skill's version is bumped and every agent pin updated). Every change is logged
  (`runs/<id>/overrides/edits.jsonl`) and G-STACK freezes what was approved (`stack_and_skills_approved`, `docs/stack-and-skills.md`).
- A choice marked **experimental** gets the right instructions, but some automated checks or the Python test run (S12) may not
  cover it yet; the card and the page say so.

## Logo and brand (S3c, G-BRAND)

S3c runs after G-STACK and before S4 (`platform_core/stages/brand.py`); its gate is **G-BRAND** (role `product_owner`).

| Run Settings → Logo and brand | S3c | G-BRAND |
|---|---|---|
| **None** (default) | passes through, writes nothing | nothing to decide |
| **Auto: generate 4 concepts to choose from** | A22 (skill `brand-identity`) designs 4 concepts: logo, mark and favicon as SVG, palette, fonts, tagline. `governance/brand_checks.py` checks them (B01 contract, B02 safe SVG, B03 sizes and square mark/favicon, B04 palette roles and text contrast ≥ 4.5:1, B05 four different concepts), with a retry, then E2 | choose on the run page (**Outputs → S3c Logo & brand → Choose**, `POST /api/brand/choose`), then Approve on the canvas; approving without a choice is refused |
| **Manual: use my logo files** | the files at **Brand files location** are checked (M01) and listed with previews | the run page's location box (`POST /api/brand/location`) checks another folder or file at once; Approve takes the checked files |

- **Request Changes** with a comment designs 4 new concepts with it and clears the earlier choice (`brand_choice`), so the
  reviewer chooses again. A decision's data `concept` (v2 API) also works as the choice.
- **Manual checks (M01)**: allowed types (images `svg png jpg jpeg webp gif ico`, fonts `ttf otf woff woff2`, documents
  `pdf md txt`; at least one image), at most 5 MB per file and 25 MB together, every SVG safe (as B02), no hidden files or
  folders and no symbolic links or junctions, and at most 200 files (a larger location, e.g. a drive root, is refused as
  "location too large"). The location box wins over Run Settings. Documents are listed separately (they are committed too).
  On approval the checked bytes are copied into `runs/<id>/brand/` and Build commits that copy (sha256 verified), so the
  commit does not depend on the source folder later.
- **On approval** `brand_approved` records the mode and the concept or files, and `docs/brand.md` is written in the run folder.
- **At the start of Build** `publish_brand` commits the files on the topic branch into the layout's `brand_dir`
  (`frontend/brand/` in `python-web-v1`, `apps/web/public/brand/` in `modular-monorepo`; never outside the repository) and
  records `brand_published: {files, commit}` in the run state. Auto writes `logo.svg`, `logo-mark.svg`, `favicon.svg`,
  `tokens.css`, `brand.md`, `brand.json`.
- The **UX (S6) and UI (S9)** agents get the brand in their context (`build_context`: palette, fonts, tagline, logo, favicon
  and `tokens.css` paths) only when `brand_published` is set, so they never reference files that were not committed.
- *None* passes through and nothing is committed. Details: [stages/brand.md](stages/brand.md).

## Repository layout (Run Settings)

A layout profile (`patterns/layouts/*.yaml`, schema `contracts/layout.schema.json`) gives the folder of each kind of component
and derives everything else from a component's `module_path`: its tests, UX specs, migrations, contract tests, import root and
package, the application entry and its shell, pytest's paths, the packaging files, the infrastructure folder, whether CI/CD
workflows may be written, and the documents folder (`governance/layout.py`).

| Profile | Code | Tests | Packaging | Documents in the repository |
|---|---|---|---|---|
| `python-web-v1` (default, the platform's original layout) | `backend/app/…`, `backend/app/integrations/…`, `backend/app/middleware/…`, workers in `backend/app/…`, `frontend/…` | `tests/<component>/` | `Dockerfile`, `compose.yaml`, `requirements.txt`, `.env.example`, `RELEASE_NOTES.md`; `infra/`, `.github/workflows/` | `docs/` (fallback `docs/agentic/`) |
| `modular-monorepo` (AIMosaic, ADR-0001) | `modules/<m>/src/<m>/`, `apps/api/src/api/` (fixed entry `api.main:app`, `routers/`, `middleware/`), `apps/workers/<w>/src/`, `apps/web/features/<f>/src/`, `db/migrations/<m>/` | `modules/<m>/tests/{unit,boundary}`, `apps/api/tests/`, `tests/contract/<m>/` | `infra/docker/api.Dockerfile`, `infra/local/compose.yaml`, `apps/api/requirements.txt`, `config/env/api/.env.example`; `infra/terraform/envs/local/`; `.github/` never changed | none (run records stay in `runs/<id>/docs/`) |

The **Repository layout** dropdown offers *Auto* and every profile (`platform_core.layout.choices()`). When the run starts,
`platform_core.layout.start_run` resolves it and saves it as `runs/<id>/overrides/layout.yaml` (with `source`), in this order:
the repository's own `.agentic/layout.yaml` (`extends: <profile>` plus overrides; dicts merge, everything else replaces), the
dropdown's profile, a profile whose `detect` folders are in the repository (Auto: `modules/*/src/` and `apps/api/src/` →
`modular-monorepo`), else `python-web-v1`. A continuing run (same Run ID, Resume, Start fresh) keeps the layout it has. The
start message says "Repository layout: <name> (<source>) — <kind>: <code folder>; …".

From then on every stage uses that layout: the architect is given the allowed folders (`prompt_block`) and the approved
architecture keeps a copy (`arch["layout"]`, checks A05 and A12); the plan and build tasks get their component's folders in
`task_context.layout`; Deliver runs pytest with the layout's test paths and packages at its paths; Release writes Terraform in
`release.infra_dir` and CI/CD only when `release.workflows` is true; the output map lists the layout's folders; the approved
documents go to `docs.root` (nothing when it is `null`); the approved logo and brand go to `brand_dir`.

Three more keys differ between the profiles. `python-web-v1` has none of them, so it behaves as before:

| Key | `python-web-v1` | `modular-monorepo` |
|---|---|---|
| `memory` | not set (true): project memory `.agentic/memory/` and `.agentic/layout.yaml` are committed after every phase | `false`: nothing under `.agentic/` is committed; the run records stay in `runs/<id>/` |
| `git.topic` | not set: the topic branch comes from `config/git.yaml` (`feature/…`, `bug_fix/…`, `hot_fix/…`) | `agent/{run_id}`: the topic branch is `agent/<run-id>` for every work type |
| `isolate_modules` | not set (false) | `true`: a backend or integration component may not import another component's package (check K12) |

Every path in a layout (including one from a repository's `.agentic/layout.yaml`) must be relative and stay inside the
repository: absolute paths, drive letters and `..` parts are refused. Profiles and the per-stage rules are explained in the
[user manual](user-manual.md#39-repository-layout-profiles).

## Gate choices (Playground card)

| Choice | Does |
|---|---|
| **Approve** | Records the approval (and runs the stage's finalize step), the next stage starts |
| **Request Changes** | Keeps the comment as feedback; the stage is reworked the next time the flow runs with this Run ID |
| **Rerun** | The same, and a new run starts now in the same session: approved stages pass through, this stage is redone |
| **Restart** | A fresh run `<run-id>-r2` with the same need and settings starts now, from S1 |
| **Stop** | Nothing more runs and no decision is recorded on the output; the next run with this Run ID shows the same review again without redoing the stage |
| **Reject** | The run is rejected |

Each choice other than Approve ends in a *Gate Outcome* node under its gate. Approving at G-URS with open questions accepts the
author's assumptions; each question is recorded as "not answered at G-URS" (answers sent in the resume request are used).

## What the Playground shows

Every node posts to the run's Playground session (the session is named after the Run ID):

- **Run Settings**: start or continue, the repository layout and where it came from, the chosen domain and stack (and any
  experimental choices), the overall progress bar, the **run plan** (every stage, its gate and status) and, when
  continuing, the **lineage** and the **tokens and cost** table.
- **P Prerequisites**: how many items are in place, what is missing, and (by mode) each install or the PowerShell steps.
- **Each stage**: "running…" with the overall progress bar; a **progress bar per agent call** (`S2 URS ▓▓▓▓▓▓░░░░ 60% · urs-writing
  done`, "attempt 2" on a retry); then the **stage output** as a readable document (intake, URS table, requirements,
  architecture, the **complete build plan**), with the stage's tokens attached.
- **After each approval**: the **lineage**: which approved output came from which stage, its fingerprint, what it was built on
  (✓ when it was built on the approved version it names), and who approved it, in which round, when.
- **Gate card**: the stage, a short summary, tokens and cost of the stage, what to review, where the documents are, and one short
  tag line the next node reads.
- **Run Summary**: progress, run plan, lineage, tokens and cost per stage with the total, documents.

The Playground column is narrow and does not draw diagrams, so there each diagram is shown as a short list (groups, boxes,
arrows; tables and fields) and a wide table as one block per row. The full documents, with the diagrams drawn, are on the Approval
Inbox run page (`http://127.0.0.1:7870/outputs?run=<run-id>`, linked from Run Settings and every stage result): Langflow with a
side bar that can be hidden or shown, holding the run's outputs (diagrams drawn) and its gates waiting for a decision.

Developers see this in the editor's Playground; people without editor access can use Langflow's **Share → Shareable Playground**.
Tokens, cost and progress for every run are also in the right-hand side bar of the Approval Inbox (http://127.0.0.1:7870).

## Use it

1. Start Langflow (`scripts\start-langflow.ps1`) and upload the flows (README → Start here). Sign in with `LANGFLOW_SUPERUSER`.
2. Open **agentic-delivery-pipeline**, set **Run Settings**: application type first, then domain, compliance, stack and
   *Prerequisites setup* (for Build and later also the **Repository**, e.g. `D:\GIT\leave-app`, and its **Repository layout**;
   *Auto* detects a modular monorepo such as `D:\GIT\AIMosaic`).
3. Open the **Playground**, type the need, send. Decide at each gate card.
4. From Build on, keep the Approval Inbox open for the phase gates. After Deliver, merge the pull request, then approve **G-MERGE**.

## Decision details

The card only picks the branch. Extra decision data can be sent in the resume request of the v2 workflows API:
`POST /api/v2/workflows/{job_id}/resume` with `{"request_id": "...", "decision": {"action_id": "approve", "reviewer": "me", "comment": "...", "answers": {"OQ-001": "..."}}}`.

## Limits

- A pause suspends the whole run (Langflow behaviour), so the canvas runs stages one after another; the build phase still runs its
  tasks in parallel inside the Build node.
- Build, Deliver and Release are one node each; their own stage gates are answered in the Approval Inbox.
- The flows are files in `workflows/langflow`, generated from code and loaded by Langflow on every start; they open locked
  (**Unlock flow** in the canvas toolbar to change Run Settings). They are built in the shape the editor keeps, so opening one
  does not mark it as changed (the Human Input gates' `decisions` field does not refresh on load; see `_stable_in_editor`).
- Repository empty: new development builds in `<platform's parent>/agentic-apps/<run-id>` (or `AGENTIC_APPS_DIR`), outside the
  platform folder; enhancements and fixes stop at Run Settings until it is set.
- Phase gates in the chat: the Phase node passes `on_gate` to `run_phase`, which puts two `ChatGates` layers in the gate
  chain. Every gate of Build, Deliver and Release (also Deliver in the bug-fix flow), E1 and E6 posts "<gate> waiting" (summary,
  what to check, the options gates.yaml leaves, the Approvals link) once its Inbox request exists, then "<gate>: <who> chose
  <decision>" from outside the role check, "<gate> refused" with the reason if the role check refuses it, or "<gate>
  withdrawn" when the phase stops first. Posting is best effort and never affects the decision. Decisions stay on the run
  page / Inbox: phase gates vary in number, can be open at the same time, and Langflow keeps the chat input busy while the
  Phase node runs. (The bug-fix flow's own S1/S2b/S7b gates are canvas nodes.)
- **Stop / Resume / Start fresh at any time** (run page, Inbox run cards, `python -m platform_core.run_control`): Stop cancels the
  Langflow job and a phase's running tasks; Resume runs the flow again with the Run ID and every phase skips what it finished
  (the scheduler rebuilds its state from the run's events); Start fresh is `<run-id>-rN` with the same choices.
- A **Document** node sits above Run Settings and each stage and phase; it shows that node's full document and the
  application's output map inside the flow page (Langflow only computes connected outputs, hence the node). The output map's
  folders come from the run's layout (`platform_core.layout.run_layout`): the code folder per kind (each component's own folder
  once the architecture names them, for a layout with one folder per module), the test folders, the packaging files, the
  infrastructure folder and the documents folder ("not published" when the layout has none).
- The approved documents are committed into the layout's `docs.root` on the topic branch (`publish_docs`, before Build and after
  Deliver); a document the project already has and the platform did not write goes to `docs.fallback` instead, or is not copied
  when the layout has no fallback; with `docs.root: null` (modular monorepo) nothing is published.
- The GUI never pushes: Deliver prepares the pull request locally; push the topic branch and open the PR yourself (or use
  `python -m platform_core.phases deliver --push`).
- There is no automatic approval. For a test run, decide each card, or approve through the v2 workflows API (above).
- Runs started through the API (scripts, agents) do not light up the canvas; follow them in the Playground session named after
  the Run ID or in the Logs panel.

Code: `platform_core/gui_pipeline.py` (logic), `platform_components/agentic_platform/*.py` (nodes), `platform_core/langflow/flows.py`
(`pipeline_flow`, `editor_ready`), `platform_core/overrides.py` (choices, Auto / Other, application type rules),
`platform_core/layout.py` and `governance/layout.py` (repository layouts), `platform_core/stages/brand.py` and
`governance/brand_checks.py` (logo and brand), `platform_core/prereqs.py` (stage P). Tests:
`tests/test_gui_pipeline.py`, `tests/test_stack_skills.py`, `tests/test_layout_gui.py`, `tests/test_brand_stage.py`, `tests/test_prereqs.py`.
