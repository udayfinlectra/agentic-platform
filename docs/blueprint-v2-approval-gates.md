# agentic-platform: Blueprint v2 — full agent workflow with human approval gates

| | |
|---|---|
| Repo | `github.com/udayfinlectra/agentic-platform`, local clone `D:\GIT\agentic-platform` |
| Branch | `ubhanu/exploration-work` (PR into `development`) |
| Status | **Draft for review**, 2026-11-26 |
| Builds on | [Blueprint v1](blueprint.md). Everything in v1 still applies unless this document changes it. |
| Decision | [ADR-0005](decisions/ADR-0005-human-approval-gates.md) supersedes [ADR-0004](decisions/ADR-0004-no-human-gates.md) |

![v2 gated workflow overview](images/00-gated-workflow-overview.svg)

*Overview: every agent stage runs its automated checks, then waits at a human gate. Full diagrams in §3; rendered SVGs in [images/](images/README.md).*

---

## 1. What changes from v1

v1 said "code decides, not people": deterministic checks passed, retried or stopped every stage, and nobody signed anything off. v2 keeps every automated check and **adds a human approval gate after every stage that produces a decision a person should own.**

| # | v1 | v2 |
|---|---|---|
| V2-1 | No human gates (ADR-0004) | **7 stage gates (G1–G7) + 3 exception gates (E1–E3)**, all on the Langflow canvas |
| V2-2 | URS open questions become assumptions | Open questions must be **answered by a person at G1**. No run continues on unconfirmed assumptions. |
| V2-3 | Budget exceeded → stop | Budget exceeded → **E1**: a person raises the budget or stops the run |
| V2-4 | Retries used up → stop | Retries used up → **E2**: a person gives guidance for one more attempt, fixes the artifact by hand, or stops |
| V2-5 | A run is one continuous execution | A run **pauses at each gate** and resumes when a decision is recorded. A run can span hours or days. |
| V2-6 | Run states: running / retrying / failed / completed | Adds **awaiting_approval** and **changes_requested** |
| V2-7 | — | **Approval Inbox** (small local web page) to review and decide; every decision is signed into the audit trail |

**Rule that does not change:** automated checks always run first. A person is never asked to approve an artifact that failed its contract, safety or traceability checks.

---

## 2. The gates

### 2.1 Stage gates (always on by default)

| Gate | After | Reviewer role | Reviews | Can decide |
|---|---|---|---|---|
| **G1 URS sign-off** | A1 URS Author + A2 URS Validator pass | Product owner | `urs.json`, validation report, **open questions** | Approve (answers recorded) · Request changes · Reject |
| **G2 Plan & budget** | A0 Planner | Tech lead | `run_plan.json`: target stack, stages on/off, budget split, est. cost | Approve · Edit budget/stages then approve · Reject |
| **G3 Requirements baseline** | A3 Requirements Analyst | Product owner | FR / NFR / AC / data model / API, trace to URS | Approve · Request changes · Reject |
| **G4 UX design** | A4 UX Design | Product owner | Screens, components, actions → FR/API (rendered wireframes) | Approve · Request changes · Reject |
| **G5 Code review disposition** | A8 Code Review | Tech lead | Review findings, code diff, trace report, secret/dep scan | Approve · Waive **major** finding with reason · Send back to A5/A6/A7 · Reject |
| **G6 Test & release readiness** | A9 Tests executed | QA lead | Test report, coverage, AC → test trace | Approve · Request more tests · Send back to code · Reject |
| **G7 Launch** | A10 DevOps package | Release owner | Dockerfile, run scripts, `.env.example`, launch target | Approve launch · Reject |

**Critical code-review findings cannot be waived at G5.** They always go back to the code agents.

### 2.2 Exception gates (opened only when something goes wrong)

| Gate | Raised when | Reviewer | Can decide |
|---|---|---|---|
| **E1 Budget** | The Budget Gate sees the run passing its budget | Tech lead | Raise budget by $X and continue · Stop |
| **E2 Retries exhausted** | A stage failed its checks `max_attempts` times | Stage owner | One more attempt with written guidance · Upload a hand-fixed artifact (re-checked) · Stop |
| **E3 Security** | Secret scan, dependency audit or forbidden-pattern check fails at A8/A10 | Tech lead | Send back with guidance · Stop (cannot be waived) |

### 2.3 Gate configuration

`config/gates.yaml` (versioned in git, so turning a gate off is a reviewed change):

```yaml
defaults:
  mode: required          # required | optional | off
  max_change_rounds: 3    # "request changes" loops before E2 opens
  reminder_hours: 24      # remind only; never auto-approve
gates:
  G1: { role: product_owner }
  G2: { role: tech_lead }
  G3: { role: product_owner }
  G4: { role: product_owner }
  G5: { role: tech_lead, waivable: [major, minor] }   # critical never waivable
  G6: { role: qa_lead }
  G7: { role: release_owner }
  E1: { role: tech_lead }
  E2: { role: stage_owner }
  E3: { role: tech_lead }
roles:                    # locally one person can hold every role
  product_owner: [udayfinlectra]
  tech_lead:     [udayfinlectra]
  qa_lead:       [udayfinlectra]
  release_owner: [udayfinlectra]
```

`optional` means the gate opens, but a reviewer can tick "auto-approve future runs while checks pass". `off` skips the gate and records that it was skipped. **There is no timeout that approves anything.**

---

## 3. The full flow

### 3.1 Master flow with gates

```mermaid
flowchart TD
    IN(["Chat input: need"]) --> SR["Start Run"]
    RES(["Resume Run<br/>run_id + decision"]) --> DISP{"Dispatcher<br/>state.next"}
    SR --> A1

    subgraph S1["Stage 1: URS"]
        A1["A1 URS Author"] --> C1{"Checks C01-C12"}
        C1 -->|pass| A2["A2 URS Validator"]
    end
    C1 -->|fail| A1
    A2 --> G1[/"G1 URS sign-off<br/>answer open questions"/]

    G1 -->|approve| A0["A0 Planner"]
    A0 --> G2[/"G2 Plan & budget"/]
    G2 -->|approve| A3["Stage 2: A3 Requirements"]
    A3 --> G3[/"G3 Requirements baseline"/]
    G3 -->|approve| A4["Stage 3: A4 UX Design"]
    A4 --> G4[/"G4 UX design"/]
    G4 -->|approve| A5["Stage 4: A5 Backend"]
    A5 --> FORK{{"fork"}}
    FORK --> A6["Stage 5a: A6 Middleware"]
    FORK --> A7["Stage 5b: A7 UI Engineer"]
    A6 --> JOIN{{"Parallel Join"}}
    A7 --> JOIN
    JOIN --> A8["Stage 6: A8 Code Review"]
    A8 --> G5[/"G5 Code review disposition"/]
    G5 -->|approve| A9["Stage 7: A9 Tests (executed)"]
    A9 --> G6[/"G6 Test & release readiness"/]
    G6 -->|approve| A10["Stage 8: A10 DevOps"]
    A10 --> G7[/"G7 Launch"/]
    G7 -->|approve| LAUNCH["Executor: launch app"]
    LAUNCH --> SUM["Run Summary"]
    SUM --> OUT(["Summary + app URL + approval log"])

    G1 -->|changes| A1
    G3 -->|changes| A3
    G4 -->|changes| A4
    G5 -->|"send back"| A5
    G6 -->|"more tests"| A9
    G6 -->|"code fix"| A5

    G1 & G2 & G3 & G4 & G5 & G6 & G7 -.->|reject| STOP["Stop Run"]
    STOP --> SUM

    DISP -.->|"resume at the gate the run paused on (G1-G7)"| G1
```

Every stage box above is the v1 stage pattern (Budget Gate → Claude Agent → Contract Gate → Stage Checks → Retry Router). In v2 its two dead ends open exception gates instead of stopping straight away:

### 3.2 Stage pattern v2

```mermaid
flowchart LR
    IN(["run ref"]) --> BG{"Budget Gate"}
    BG -->|ok| AG["Claude Agent<br/>agent_id = aNN"]
    BG -->|over| E1[/"E1 Budget"/]
    E1 -->|"raise budget"| AG
    E1 -->|stop| STOP["Stop Run"]
    AG --> CG{"Contract Gate"}
    CG -->|pass| SC{"Stage Checks"}
    CG -->|fail| RR{"Retry Router<br/>attempt < max?"}
    SC -->|fail| RR
    SC -->|"security fail"| E3[/"E3 Security"/]
    RR -->|yes| AG
    RR -->|no| E2[/"E2 Retries exhausted"/]
    E2 -->|"guidance / hand fix"| AG
    E2 -->|stop| STOP
    E3 -->|"send back"| AG
    E3 -->|stop| STOP
    SC -->|pass| GATE[/"Stage gate Gn"/]
    GATE -->|approve| OUT(["next stage"])
    GATE -->|"request changes<br/>(comments = feedback)"| AG
    GATE -->|reject| STOP
```

### 3.3 Approval Gate node: pause and resume

Langflow executes a flow from start to end; it has no built-in "wait for a person" step. The platform therefore **ends the execution at a gate and starts a new one when the decision arrives.** No process sits waiting.

```mermaid
sequenceDiagram
    autonumber
    participant F as Langflow flow
    participant G as Approval Gate node
    participant RS as Run store
    participant IN as Approval Inbox
    participant H as Reviewer
    participant R as Resume Run + Dispatcher

    F->>G: stage passed all checks
    G->>RS: write approvals/Gn-request.json<br/>(artifact SHA-256, summary, diff vs last round)
    G->>RS: state = awaiting_approval, next = Gn
    G-->>F: end execution (run paused)
    RS-->>IN: request listed
    H->>IN: open Gn, read artifacts and checks
    H->>IN: decide: approve / changes / reject (+ comment, answers)
    IN->>RS: write approvals/Gn-decision.json (who, role, when, decision, hashes)
    IN->>R: POST /api/v1/run/master {run_id, gate: Gn}
    R->>RS: verify artifact hashes unchanged since request
    alt approve
        R-->>F: continue at node after Gn
    else request changes
        R-->>F: back to stage agent, comments as feedback (round + 1)
    else reject
        R-->>F: Stop Run
    end
```

| Node (new in v2) | Purpose |
|---|---|
| **Approval Gate** | Freezes the artifacts (hashes), writes the request, sets `awaiting_approval`, ends execution. Config on the canvas: gate id, artifacts to show, allowed decisions. |
| **Resume Run** | Second chat/API input of the master flow. Takes `run_id` + gate id. |
| **Dispatcher** | Reads `state.json` and routes to the right branch after the gate. Refuses to resume if an artifact changed after the request (approval would no longer match what was approved). |
| **Exception Gate** | Same as Approval Gate, opened by Budget Gate, Retry Router or Stage Checks (E1–E3). |

The master flow stays **one canvas**: two entry points (Start Run, Resume Run) and a dispatcher, so the whole process is still visible and editable in the GUI.

### 3.4 Approval Inbox

A small local web page served by `platform_core.approvals` at `http://127.0.0.1:7870` (no new cloud services):

- List of runs waiting on you, grouped by gate, with age.
- Per gate: rendered artifact (URS as a document, requirements as tables, UX as wireframes, code as a diff), the automated check results, cost so far, and the previous round's comments.
- Decision buttons limited to what `gates.yaml` allows; comment required for changes, waive and reject.
- G1 shows each open question with an answer box; approval requires every question answered.

Fallback without the inbox: type `/approve G3 run-0042 "looks good"` in the Langflow Playground; the Resume Run input parses it.

### 3.5 Run lifecycle v2

```mermaid
stateDiagram-v2
    [*] --> running : Start Run
    running --> running : stage passed, gate off
    running --> retrying : checks failed, attempt < max
    retrying --> running : agent fixed output
    running --> awaiting_approval : stage gate or exception gate opened
    retrying --> awaiting_approval : attempts used up (E2)
    awaiting_approval --> running : approved
    awaiting_approval --> changes_requested : changes requested
    changes_requested --> running : agent reworks with comments
    changes_requested --> awaiting_approval : max change rounds reached (E2)
    awaiting_approval --> failed : rejected / stopped
    running --> completed : app launched after G7
    completed --> stopped : app_cli stop
    failed --> [*]
    stopped --> [*]
```

---

## 4. Audit trail

Each run folder gains `approvals/`:

| File | Contains |
|---|---|
| `Gn-request-rK.json` | gate, round K, artifact names + SHA-256, check results, cost at request time |
| `Gn-decision-rK.json` | reviewer id, role, timestamp (UTC), decision, comment, waived findings, G1 answers, artifact hashes approved |

Rules:
1. An approval is bound to the exact artifact hashes. If anything changes afterwards, the approval is void and the gate reopens.
2. Approvals are append-only; a new round adds files, it never edits old ones.
3. The Run Summary ends with an **approval log**: every gate, who decided, when, and what was waived.
4. Optional separation of duties (`gates.yaml: separation: true`): the person who started the run cannot approve G5–G7. Off by default for single-user local use.

---

## 5. Cost and time

| | Effect |
|---|---|
| Tokens | Gates themselves cost nothing. Each "request changes" round re-runs one agent (~$0.25–0.50 on Opus 5.5 with prompt caching). |
| Caching | A run paused longer than the cache lifetime loses its cache; the first call after resume pays full input price for the system block. |
| Elapsed time | Set by reviewers. 7 gates at a few minutes each locally; days if roles are spread across people. Reminders only, no auto-approve. |
| Budget | D4's $5 per run still applies; E1 lets a person raise it instead of losing the run. |

---

## 6. Build phases (v2 changes in bold)

| Phase | Delivers | Done when |
|---|---|---|
| P1 | Langflow spike: retry cycles, parallel join, **pause/resume across two executions** | Spike flow pauses at a dummy gate and resumes from the API |
| P2 | Custom nodes incl. **Approval Gate, Resume Run, Dispatcher**; stage pattern v2; Stage 1 URS **+ G1**; **`config/gates.yaml`**; **approval records** | URS stage stops at G1 and resumes after approval |
| P3 | Stages 2–5 **+ G2, G3, G4** | Leave-app sample passes offline with the fake LLM and scripted approvals |
| P4 | A8, A9, isolated executor **+ G5, G6, E3** | Waiver rules enforced; critical finding cannot be waived |
| P5 | A0, A10, Budget Gate, Run Summary **+ G7, E1, E2, Approval Inbox page** | One live end-to-end run with every gate decided in the inbox |
| P6 | Flow lint CI: **every stage gate present unless `gates.yaml` says off**; docs | Clean CI; ready to merge |

---

## 7. Open decisions

| # | Question | Recommendation |
|---|---|---|
| D6 | Approval UI: small local Approval Inbox page, or only Playground commands? | Inbox page (P5), Playground commands from P2 so gates work early |
| D7 | Which code-review findings may G5 waive? | Major and minor with a written reason; critical never |
| D8 | One person holding every role, or named people per role? | One person locally; roles still recorded so moving to a team needs only `gates.yaml` |
| D9 | Should any gate default to `optional`? | No. All required until a few runs have been reviewed, then consider G2 and G7 as optional |
| D1–D5 | From v1 | Unchanged |
