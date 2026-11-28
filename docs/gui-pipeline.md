# GUI agentic pipeline in Langflow

Two flows on the Langflow canvas run the platform end to end, with every gate as Langflow's native **Human Input** node.

| Flow | Path on the canvas |
|---|---|
| `agentic-delivery-pipeline` | Chat Input (the need) → **Run Settings** → S1 Intake → **G-INTAKE** → S2 URS → **G-URS** → S3 Requirements → **G-REQ** → S3b Stack & skills → **G-STACK** → S4 Architecture → **G-ARCH** → S5 Plan → **G-PLAN** → Build → Deliver → **G-MERGE** → Release → Run Summary |
| `agentic-bug-fix` | Chat Input (the bug report) → **Run Settings** (work type `bug_fix` or `hot_fix`, repository) → S1 Intake → **G-INTAKE** → S2b Bug investigation → **G-BUG** → S7b Scoped fix → **G-FIX** → Deliver → Run Summary |

## Stack and skills (Run Settings, S3b, G-STACK)

The skills and the approved stack decide what is built, so they are chosen and reviewed before the architect starts:

- **Run Settings** (canvas node): a dropdown per single choice and a multi-select per multiple choice, from
  `patterns/stack_options.yaml`: UI framework (vanilla JS, React, Next.js, Angular, Vue, Svelte, htmx), styling, backend (FastAPI,
  Django, Flask, Express, NestJS, Spring Boot, .NET, Go), API style (REST, GraphQL, gRPC), database (PostgreSQL, MySQL, MariaDB,
  SQL Server, SQLite, MongoDB), cache / queue, sign-in (session, JWT, OIDC, API keys, none), integrations (Stripe, Razorpay,
  PayPal, SendGrid, SES, SMTP, Twilio, MSG91, Google Maps, Mapbox, S3, Azure Blob, FCM, LLM API), extra tests (Playwright, Cypress,
  axe, Pact, k6) and runtime. A new run applies them; a continuing run keeps what was chosen or edited at G-STACK.
- **S3b Stack & skills** shows the stack and every skill (with version) the later stages use; **G-STACK** approves it.
- **Edit on the fly** in the Approval Inbox → *Stack & skills* (`http://127.0.0.1:7870/skills?run=<run-id>`, linked from the card):
  radio buttons and checkboxes for the stack, and the text of every SKILL.md. *Save for this run* changes only this run; *Save to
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

- **Run Settings**: start or continue, the overall progress bar, the **run plan** (every stage, its gate and status) and, when
  continuing, the **lineage** and the **tokens and cost** table.
- **Each stage**: "running…" with the overall progress bar; a **progress bar per agent call** (`S2 URS ▓▓▓▓▓▓░░░░ 60% · urs-writing
  done`, "attempt 2" on a retry); then the **stage output** as a readable document (intake, URS table, requirements,
  architecture, the **complete build plan**), with the stage's tokens attached.
- **After each approval**: the **lineage**: which approved output came from which stage, its fingerprint, what it was built on
  (✓ when it was built on the approved version it names), and who approved it, in which round, when.
- **Gate card**: the stage, a short summary, tokens and cost of the stage, what to review, where the documents are, and one short
  tag line the next node reads.
- **Run Summary**: progress, run plan, lineage, tokens and cost per stage with the total, documents.

Developers see this in the editor's Playground; people without editor access can use Langflow's **Share → Shareable Playground**.
Tokens, cost and progress for every run are also in the right-hand side bar of the Approval Inbox (http://127.0.0.1:7870).

## Use it

1. Start Langflow (`scripts\start-langflow.ps1`) and upload the flows (README → Start here). Sign in with `LANGFLOW_SUPERUSER`.
2. Open **agentic-delivery-pipeline**, set **Run Settings** (for Build and later: the **Repository**, e.g. `D:\GIT\leave-app`).
3. Open the **Playground**, type the need, send. Decide at each gate card.
4. From Build on, keep the Approval Inbox open for the phase gates. After Deliver, merge the pull request, then approve **G-MERGE**.

## Decision details

The card only picks the branch. Extra decision data can be sent in the resume request of the v2 workflows API:
`POST /api/v2/workflows/{job_id}/resume` with `{"request_id": "...", "decision": {"action_id": "approve", "reviewer": "me", "comment": "...", "answers": {"OQ-001": "..."}}}`.

## Limits

- A pause suspends the whole run (Langflow behaviour), so the canvas runs stages one after another; the build phase still runs its
  tasks in parallel inside the Build node.
- Build, Deliver and Release are one node each; their own stage gates are answered in the Approval Inbox.
- Langflow's editor marks this flow as changed right after opening it (it normalises nodes built in code); saving it is harmless.

Code: `platform_core/gui_pipeline.py` (logic), `platform_components/agentic_platform/*.py` (nodes), `platform_core/langflow/flows.py`
(`pipeline_flow`, `editor_ready`). Tests: `tests/test_gui_pipeline.py`.
