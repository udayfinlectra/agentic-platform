# GUI agentic pipeline in Langflow

Two flows on the Langflow canvas run the platform end to end, with every gate as Langflow's native **Human Input** node. For a step-by-step guide (setup, every Run Settings field, troubleshooting) see the [user manual](user-manual.md).

| Flow | Path on the canvas |
|---|---|
| `agentic-delivery-pipeline` | Chat Input (the need) → **Run Settings** → P Prerequisites → S1 Intake → **G-INTAKE** → S2 URS → **G-URS** → S3 Requirements → **G-REQ** → S3b Stack & skills → **G-STACK** → S4 Architecture → **G-ARCH** → S5 Plan → **G-PLAN** → Build → Deliver → **G-MERGE** → Release → Run Summary |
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
- **S3b Stack & skills** shows the stack and every skill (with version) the later stages use; **G-STACK** approves it.
- **Edit on the fly** in the Approval Inbox → *Stack & skills* (`http://127.0.0.1:7870/skills?run=<run-id>`, linked from the card):
  radio buttons and checkboxes for the application type, domain and stack (groups follow the application type, "Other" opens a
  text box), and the text of every SKILL.md. *Save for this run* changes only this run; *Save to
  catalog* changes all future runs (the skill's version is bumped and every agent pin updated). Every change is logged
  (`runs/<id>/overrides/edits.jsonl`) and G-STACK freezes what was approved (`stack_and_skills_approved`, `docs/stack-and-skills.md`).
- A choice marked **experimental** gets the right instructions, but some automated checks or the Python test run (S12) may not
  cover it yet; the card and the page say so.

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

- **Run Settings**: start or continue, the chosen domain and stack (and any experimental choices), the overall progress bar, the **run plan** (every stage, its gate and status) and, when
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
   *Prerequisites setup* (for Build and later also the **Repository**, e.g. `D:\GIT\leave-app`).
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
  application's output map inside the flow page (Langflow only computes connected outputs, hence the node).
- The GUI never pushes: Deliver prepares the pull request locally; push the topic branch and open the PR yourself (or use
  `python -m platform_core.phases deliver --push`).
- There is no automatic approval. For a test run, decide each card, or approve through the v2 workflows API (above).
- Runs started through the API (scripts, agents) do not light up the canvas; follow them in the Playground session named after
  the Run ID or in the Logs panel.

Code: `platform_core/gui_pipeline.py` (logic), `platform_components/agentic_platform/*.py` (nodes), `platform_core/langflow/flows.py`
(`pipeline_flow`, `editor_ready`), `platform_core/overrides.py` (choices, Auto / Other, application type rules),
`platform_core/prereqs.py` (stage P). Tests: `tests/test_gui_pipeline.py`, `tests/test_stack_skills.py`, `tests/test_prereqs.py`.
