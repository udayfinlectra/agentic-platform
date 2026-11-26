# agentic-platform: Blueprint v1 (Langflow GUI orchestration + Claude API)

| | |
|---|---|
| Repo | `github.com/udayfinlectra/agentic-platform`, local clone `D:\GIT\agentic-platform` |
| Branch | `development` (merged to `main` after review) |
| Status | **Draft for review**, 2026-11-26 |
| Builds on | [udayfinlectra/Agentic-dev](https://github.com/udayfinlectra/Agentic-dev) PoC. Findings: [poc-crawl.md](poc-crawl.md) |
| Decisions | [ADR-0001 to ADR-0004](decisions/README.md) |

---

## 1. Goal

One platform that takes a plain-English need and delivers a **running, tested app**, where:

1. **The orchestration is the Langflow canvas.** Every agent, check, retry loop, parallel branch and stop is a visible node or edge. You change the process by editing the graph in the GUI, not by editing Python.
2. **Claude is the only LLM provider.** Each agent calls the Claude API with structured JSON output that must match its contract schema.
3. **Code decides, not people.** No human approval gates. Deterministic checks (outside the LLM) pass, retry or stop each stage.
4. **Everything traces.** `URS → FR/NFR → AC → screen/endpoint → code file → test`, checked at review and test time.
5. **Everything is auditable.** Each run keeps the inputs, raw model answers, token usage, cost, check results and generated files.

### 1.1 What changes from the PoC

| # | Agentic-dev PoC | agentic-platform | Why |
|---|---|---|---|
| C1 | Langflow is a straight line of 12 identical "Pipeline Stage" blocks. Retries, stop rules and stage logic are hidden in `orchestration/pipeline/stages.py`. | Langflow **is** the orchestrator. Agent, gate, router, parallel and stop nodes appear on the canvas; each stage is a reusable sub-flow. | You asked for GUI-based orchestration. The PoC's GUI could not show or change any decision. |
| C2 | Google Gemini (`GeminiClient`, `GOOGLE_API_KEY`, temperature per agent) | **Claude API** through the official `anthropic` Python SDK. Structured outputs, prompt caching, effort per agent, refusal fallbacks. | Your decision. Note: current Claude models reject `temperature`, so tuning moves to `effort`. |
| C3 | Six agents built and A0/A10 empty. A6 and A7 run one after the other. | A0 Planner is the master flow. A6 ∥ A7 run in parallel. A10 DevOps packages the app. | Completes the design from the PoC blueprint. |
| C4 | Generated code runs on the host ("guard rail, not a sandbox") | Generated code runs in an **isolated executor** (decision D3) | Running AI-written code on the host is the PoC's largest risk |
| C5 | Cost caps `null` | Token and USD **ledger per call**, run budget enforced by a Budget Gate node | Claude usage is billed per token |
| C6 | Human gates G1/G2/G4 designed, switched off | **Removed from scope.** Code checks decide. | You confirmed that no approval gate is needed |

**Kept unchanged from the PoC** (copied over, then adapted): JSON contracts, the `governance` package (URS checks, verdict rule, Python safety, route conformance, traceability), agent role/prompt/skills/boundary files, URS template, the 90% test-coverage rule, and "git is the source of truth for flows".

---

## 2. Architecture

### 2.1 System context

```mermaid
flowchart LR
    U(["User / browser"])
    subgraph LOCAL["Developer machine: D:\GIT\agentic-platform"]
        direction LR
        subgraph LF["Langflow 1.13.2 (127.0.0.1:7860)"]
            CANVAS["Flow canvas<br/>master flow + stage sub-flows"]
            PG["Playground / chat"]
            GV[("Global Variables<br/>ANTHROPIC_API_KEY")]
        end
        subgraph PKG["Python packages (installed editable in .venv)"]
            CMP["platform_components<br/>custom Langflow nodes"]
            GOV["governance<br/>contracts, checks, verdicts"]
            CORE["platform_core<br/>Claude client, run store, ledger, executor"]
        end
        RS[("runs/run-id/<br/>state, artifacts, llm, ledger, workspace")]
        EX["Isolated executor<br/>pytest + app launch"]
        GIT[("Git: flows JSON, agents,<br/>contracts, config")]
    end
    CL["Claude API<br/>api.anthropic.com"]
    APP(["Generated app<br/>http://127.0.0.1:port"])

    U -->|"describe need"| PG
    PG --> CANVAS
    CANVAS --> CMP
    CMP --> GOV
    CMP --> CORE
    CORE -->|"Messages API, JSON schema output"| CL
    CORE --> RS
    CORE --> EX
    EX --> APP
    U -->|"open"| APP
    GIT -->|"auto-load flows on start"| CANVAS
    GV -.->|"credential"| CMP
```

| Layer | Owns | Rule |
|---|---|---|
| **Langflow canvas** | Order of stages, branching, retry loops, parallelism, stop | All control flow lives here and is exported to `flows/*.json` in git |
| **platform_components** | Thin custom nodes (§4) | No business logic. Each node calls `governance` or `platform_core`. |
| **governance** | Contracts (V1), stage checks, verdicts, traceability | Pure functions. Never calls an LLM. 90% coverage gate. |
| **platform_core** | Claude client, prompt assembly, run store, cost ledger, executor | The only code that touches the network, disk or processes |
| **agents/** | Role, prompt, skills, boundaries per agent | Plain files, versioned. Prompts are never pasted into nodes. |

### 2.2 Repository layout (target)

```
agentic-platform/
├── README.md
├── docs/            blueprint.md · poc-crawl.md · diagrams/*.mmd · decisions/ (ADRs)
├── config/          models.yaml (model + effort per agent) · budgets.yaml · platform.yaml
├── agents/          a00-planner … a10-devops (role.md · prompt.md · skills.yaml · boundaries.yaml)
├── contracts/       JSON Schemas per hand-off (urs, requirements, ux_spec, code_bundle, review, test_report, …)
├── governance/      checks and verdicts (from PoC, extended)
├── platform_core/   claude.py · prompts.py · runstore.py · ledger.py · executor/ · state.py
├── platform_components/  custom Langflow nodes (§4)
├── flows/           exported Langflow flows: master.json + stage-*.json (git = source of truth)
├── templates/       URS template, app scaffolds
├── patterns/        approved code patterns per target stack
├── tests/           governance, core, components, flow lint, fixtures (leave_app from PoC)
└── (git-ignored)    .venv/ .langflow/ .uv/ .env runs/
```

---

## 3. Agents

| ID | Agent | Input | Output contract | Model (default) | Effort |
|---|---|---|---|---|---|
| A0 | **Planner** (master flow + one LLM call) | need, URS | `run_plan.json`: stages on/off, target stack, budget split | claude-opus-5-5 | medium |
| A1 | URS Author | need, validator errors | `urs.json` | claude-opus-5-5 | medium |
| A2 | URS Validator | `urs.json` + deterministic report | `urs_validation_report.json` | claude-opus-5-5 | high |
| A3 | Requirements Analyst | URS | `requirements.json` (FR/NFR/AC/data model/API, each with `urs_ref`) | claude-opus-5-5 | medium |
| A4 | UX Design | requirements | `ux_spec.json` (screens, components, actions → FR/API) | claude-opus-5-5 | medium |
| A5 | Backend | requirements, ux_spec | `code_bundle.json` (FastAPI + SQLAlchemy) | claude-opus-5-5 | high |
| A6 | Middleware | backend bundle | `code_bundle.json` (CORS, errors, auth stub) | claude-opus-5-5 | medium |
| A7 | UI Engineer | ux_spec, API routes | `code_bundle.json` (HTML/CSS/JS) | claude-opus-5-5 | high |
| A8 | Code Review | all bundles, trace | `review_report.json` | claude-opus-5-5 | high |
| A9 | Test | bundles, requirements | `code_bundle.json` (pytest) + executed `test_report.json` | claude-opus-5-5 | high |
| A10 | DevOps | bundles, test report | `code_bundle.json` (Dockerfile, run scripts, `.env.example`) | claude-opus-5-5 | medium |

Model and effort live only in `config/models.yaml`. Each agent folder keeps the PoC's four files; `boundaries.yaml` gains `max_attempts`, `max_output_tokens`, `budget_usd` and `file_scope`.

**Independence of checkers.** The PoC put checkers (A2, A8) on a different model from authors. With one Claude default, independence comes from a separate prompt, no shared conversation, higher effort, and deterministic checks running before and after the model. Using Claude Sonnet 5.5 for authors (cheaper) and Opus 5.5 for checkers is open decision **D1**.

---

## 4. Langflow building blocks (custom nodes)

Each node is a thin class in `platform_components/`. They appear in the sidebar under **Agentic Platform**.

```mermaid
classDiagram
    direction LR
    class StartRun {
        +need: Message
        +run: RunRef
        creates runs/run-id/
    }
    class ClaudeAgent {
        +agent_id: dropdown a00..a10
        +context: RunRef
        +feedback: Errors
        +artifact: RunRef
        loads agents/ files, calls Claude
        JSON schema output = contract
    }
    class ContractGate {
        +artifact: RunRef
        +pass: RunRef
        +fail: Errors
        V1 schema validation
    }
    class StageChecks {
        +stage: dropdown
        +pass: RunRef
        +fail: Errors
        governance stage rules
    }
    class RetryRouter {
        +max_attempts: int
        +retry: Errors
        +give_up: Errors
        bounded loop back to agent
    }
    class BudgetGate {
        +run: RunRef
        +ok: RunRef
        +over: Errors
        reads cost ledger
    }
    class ParallelJoin {
        +a: RunRef
        +b: RunRef
        +joined: RunRef
    }
    class Executor {
        +mode: tests or launch
        +pass: RunRef
        +fail: Errors
        isolated pytest and app start
    }
    class StopRun {
        +reason: Errors
        marks run failed
    }
    class RunSummary {
        +run: RunRef
        +summary: Message
    }
    StartRun --> ClaudeAgent
    ClaudeAgent --> ContractGate
    ContractGate --> StageChecks : pass
    ContractGate --> RetryRouter : fail
    StageChecks --> RetryRouter : fail
    RetryRouter --> ClaudeAgent : retry with errors
    RetryRouter --> StopRun : give up
    StageChecks --> BudgetGate : pass
    BudgetGate --> RunSummary
    Executor --> RunSummary
    ParallelJoin --> ClaudeAgent
```

| Node | Purpose | Calls |
|---|---|---|
| **Start Run** | Creates `runs/<run-id>/`, writes the need | `platform_core.runstore` |
| **Claude Agent** | One generic node for every agent; `agent_id` picks role, prompt, contract, model, effort | `platform_core.claude` |
| **Contract Gate** | V1: output matches its JSON Schema | `governance.contracts` |
| **Stage Checks** | Stage rules: URS C01–C12, traceability, Python safety, route conformance, file scope | `governance.*` |
| **Retry Router** | Sends errors back to the agent while `attempt < max_attempts`, else to Stop Run | run state |
| **Budget Gate** | Stops the run when the ledger passes the run budget | `platform_core.ledger` |
| **Parallel Join** | Waits for both A6 and A7 branches, merges their bundles | run state |
| **Executor** | Runs generated tests, then starts the app, inside the isolated executor | `platform_core.executor` |
| **Stop Run** | Marks the run failed with the reason; later nodes skip themselves | run state |
| **Run Summary** | Stage table, costs, assumptions, where/why it stopped, app URL | run state |

**Nodes pass a run reference, not documents.** Artifacts stay on disk in the run folder, so large code bundles never travel through the canvas, and any node can be re-run from its run folder.

**Langflow capability check (first task of phase P1).** The design needs bounded cycles (retry loop) and two branches joining. Langflow 1.13.2 has conditional routing and loop support, but cyclic edges back into an upstream node must be proven in a spike. **Fallback if cycles are not reliable:** each stage becomes a "Stage" sub-flow whose Retry Router re-invokes the agent node internally (still configured on the canvas: max attempts, agent, checks), and the master flow stays acyclic.

---

## 5. Flows

### 5.1 Master flow: Need → Running App

```mermaid
flowchart TD
    IN(["Chat input: need"]) --> SR["Start Run"]
    SR --> S1

    subgraph S1["Stage 1: URS"]
        A1["A1 URS Author"] --> URSCHK{"Contract + URS checks C01-C12"}
        URSCHK -->|pass| A2["A2 URS Validator"]
        A2 --> VERDICT{"Verdict rule"}
    end

    VERDICT -->|"pass or needs_clarification<br/>(open questions become assumptions)"| PL["A0 Planner<br/>run_plan.json"]
    URSCHK -->|"fail, attempt < 2"| A1
    VERDICT -->|"fail, attempt < 2"| A1

    PL --> S2["Stage 2: A3 Requirements<br/>trace to URS"]
    S2 --> S3["Stage 3: A4 UX Design<br/>trace to FR and API"]
    S3 --> S4["Stage 4: A5 Backend<br/>all spec endpoints"]
    S4 --> FORK{{"fork"}}
    FORK --> S5["Stage 5a: A6 Middleware"]
    FORK --> S6["Stage 5b: A7 UI Engineer<br/>calls only real routes"]
    S5 --> JOIN{{"Parallel Join"}}
    S6 --> JOIN
    JOIN --> S7["Stage 6: A8 Code Review"]
    S7 -->|"no critical findings"| S8["Stage 7: A9 Tests<br/>generated + executed"]
    S8 -->|"tests pass"| S9["Stage 8: A10 DevOps<br/>package + run scripts"]
    S9 --> LAUNCH["Executor: launch app"]
    LAUNCH --> SUM["Run Summary"]
    SUM --> OUT(["Chat output: summary + app URL"])

    S7 -->|"critical finding"| STOP["Stop Run"]
    S2 & S3 & S4 & S5 & S6 & S8 & S9 -.->|"checks failed twice<br/>or budget exceeded"| STOP
    URSCHK -.->|"failed twice"| STOP
    VERDICT -.->|"failed twice"| STOP
    STOP --> SUM
```

### 5.2 Stage pattern (every stage reuses it)

```mermaid
flowchart LR
    IN(["run ref"]) --> BG{"Budget Gate"}
    BG -->|ok| AG["Claude Agent<br/>agent_id = aNN"]
    BG -->|over budget| STOP["Stop Run"]
    AG --> CG{"Contract Gate<br/>V1 JSON Schema"}
    CG -->|pass| SC{"Stage Checks<br/>scope, safety, syntax,<br/>routes, trace"}
    CG -->|fail| RR{"Retry Router<br/>attempt < max?"}
    SC -->|fail| RR
    RR -->|"yes: errors as feedback"| AG
    RR -->|no| STOP
    SC -->|pass| OUT(["run ref → next stage"])
```

Each stage is exported as its own sub-flow (`flows/stage-<name>.json`) and placed in the master flow, so a stage can be opened, tested in the Playground with a saved run folder, and changed without touching the rest.

### 5.3 One Claude call inside the Claude Agent node

```mermaid
sequenceDiagram
    autonumber
    participant N as Claude Agent node
    participant P as platform_core.prompts
    participant RS as Run store
    participant C as platform_core.claude
    participant API as Claude API
    participant L as Cost ledger

    N->>RS: load inputs for agent (artifacts by contract name)
    N->>P: build request(agent_id, inputs, feedback)
    P-->>N: system = role + prompt + contract (stable, cached)<br/>user = inputs + previous errors (volatile)
    N->>C: generate(model, effort, schema, system, user)
    C->>API: messages.stream(model, output_config{format: json_schema, effort},<br/>cache_control on system, fallbacks)
    API-->>C: final message (JSON), usage, stop_reason
    alt stop_reason = refusal or max_tokens
        C-->>N: error → Retry Router
    else ok
        C->>L: append tokens in/out/cache, USD, model, latency
        C->>RS: save raw answer llm/stage-attempt-agent.json
        C-->>N: parsed JSON
        N->>RS: save artifacts/contract.json
    end
```

### 5.4 Trace chain checked by A8 and A9

```mermaid
flowchart LR
    URS["URS-001"] --> FR["FR-001 / NFR-001"]
    FR --> AC["AC-001 (Gherkin)"]
    FR --> API["API: POST /leave"]
    FR --> SCR["Screen: Request leave"]
    API --> CODE["backend/app/routes.py"]
    SCR --> UI["frontend/app.js"]
    AC --> TEST["tests/test_api.py::test_ac_001"]
    CODE --> TEST
```

---

## 6. Claude API usage

| Topic | Design |
|---|---|
| SDK | Official `anthropic` Python SDK inside `platform_core/claude.py`. Langflow's built-in Anthropic block is **not** used for agents, because the platform needs schema output, caching, the ledger and refusal handling in one place. It can still be used for ad-hoc chat flows. |
| Default model | `claude-opus-5-5` for every agent ($4 / $20 per million input / output tokens). Per-agent override in `config/models.yaml` (decision D1). |
| Output | Structured outputs: `output_config.format` = the agent's contract JSON Schema. The Contract Gate still re-validates (defence in depth). |
| Thinking | Adaptive thinking (always on for Opus 5.5). Depth set by `effort` per agent; Opus 5.5 defaults to `medium`, so effort is always set explicitly. |
| Sampling | No `temperature` / `top_p`: current Claude models reject them. The PoC's temperature table is dropped. |
| Long outputs | Streaming with `get_final_message()`; `max_tokens` per agent from boundaries (code agents up to 64K). |
| Prompt caching | System block = role + prompt + contract + patterns, marked `cache_control`. Retries and re-runs reuse it. Volatile input goes after the breakpoint. Cache hits checked in the ledger (`cache_read_input_tokens`). |
| Refusals | Check `stop_reason` before reading output. Server-side `fallbacks: "default"` (beta) enabled; a refusal that still ends the call becomes a stage error. |
| Errors | SDK retries 429/5xx (`max_retries`); a typed-exception chain maps the rest to stage errors. |
| Secret | `ANTHROPIC_API_KEY` as a Langflow Global Variable (type Credential), mirrored in git-ignored `.env`. Never in flows, prompts, `.env.example` or logs. You will create it later; until then the flows run against the PoC's scripted fake LLM in tests. |
| Cost | Every call logs tokens and USD to `runs/<id>/ledger.jsonl`. Budget Gate enforces `config/budgets.yaml` (per run and per agent). |

**Rough cost per run (estimate, to be measured in P2):** about 11 calls. If each call averages ~15K input and ~10K output tokens (thinking included), that comes to roughly 165K in and 110K out, about **$2.90 per run on Opus 5.5** before caching. Retries add to this. Using Sonnet 5.5 for the authoring agents would roughly halve it (D1).

---

## 7. Governance

Carried over from the PoC `governance` package, extended:

| # | Validator | Where | Status |
|---|---|---|---|
| V1 | Contract schema | Contract Gate, every stage | PoC ✔ |
| V2 | Route conformance: backend covers spec API; UI calls only real routes | Stage checks A5/A7 | PoC ✔ |
| V3 | Syntax / build / lint of generated code | Stage checks A5–A7, A9, A10 | PoC partly ✔ (syntax); lint new |
| V4 | Forbidden patterns, import allow-list, file scope | Stage checks code agents | PoC ✔ |
| V5 | No invented IDs, files, packages | Stage checks all | new |
| V6 | Traceability URS→FR→AC→screen/API→code→test | Stage checks A3, A4, A8, A9 | PoC partly ✔ (to screen) |
| V7 | Secret scan + dependency audit of generated app | Stage checks A8, A10 | new |
| V8 | Tests executed and passing, coverage threshold | Executor A9 | PoC ✔ (pass); coverage new |
| V9 | LLM judge | A2, A8 (separate prompt, high effort) | PoC ✔ |
| V10 | Flow lint: exported flows have no secrets, only allowed node types, every agent node followed by a Contract Gate | CI on `flows/*.json` | new |

Rules kept from the PoC: deterministic first, LLM second. Agents cannot edit or skip their validators. Every check gets pass, fail and boundary tests before it is wired into a flow.

---

## 8. Runs, state and audit

```mermaid
stateDiagram-v2
    [*] --> running : Start Run
    running --> running : stage passed
    running --> retrying : checks failed, attempt < max
    retrying --> running : agent fixed output
    retrying --> failed : attempts used up
    running --> failed : critical review finding / budget exceeded / tests fail twice
    running --> completed : app launched
    completed --> stopped : app_cli stop
    failed --> [*]
    stopped --> [*]
```

`runs/<run-id>/` (git-ignored): `state.json` · `artifacts/` (one file per contract) · `llm/` (raw answers) · `ledger.jsonl` (tokens, USD, latency per call) · `checks/` (every check result) · `workspace/` (generated app) · `logs/`.

---

## 9. Execution safety

Generated code is untrusted. The executor runs `pytest` and the app **outside the platform's own Python process and outside the repo's `.venv`**, with no network except localhost, a time limit and a memory limit. Options (decision **D3**):

| Option | Isolation | Needs | Fit for 8 GB laptop |
|---|---|---|---|
| A. Windows Sandbox (`.wsb`) | VM-level, disposable | Windows 11 Pro feature on | Good; ~1 GB while running |
| B. Docker / Podman container | Container | Docker Desktop or Podman (+2–4 GB RAM) | Tight |
| C. Restricted subprocess (PoC way) + separate venv + no network | Process only | Nothing | Weakest; PoC already rejected as "not a sandbox" |

Recommendation: **A for local**, B when the platform moves to a server.

---

## 10. Deployment

| Phase | Where | Cost |
|---|---|---|
| Now (P1–P5) | Local Windows, Langflow at `127.0.0.1:7860`, everything inside `D:\GIT\agentic-platform` | Claude API tokens only |
| Later (optional) | Langflow as a container on the existing EKS `cluster-01` behind the existing ALB, run store on existing storage | **Ask first**: no new billable AWS resources without approval |

---

## 11. Build phases

```mermaid
gantt
    title agentic-platform build phases (one phase = one PR into development)
    dateFormat YYYY-MM-DD
    axisFormat %d %b
    section Foundation
    P0 Repo + blueprint (this)               :done, p0, 2026-11-26, 1d
    P1 Langflow spike, port governance, Claude client :p1, after p0, 4d
    section Pipeline
    P2 Stage pattern + URS stage on canvas   :p2, after p1, 4d
    P3 Stages A3-A7, parallel A6 and A7      :p3, after p2, 5d
    P4 Review, tests, isolated executor      :p4, after p3, 5d
    section Platform
    P5 A0 planner, A10 DevOps, budgets, summary :p5, after p4, 4d
    P6 Hardening, flow lint CI, docs         :p6, after p5, 3d
```

| Phase | Delivers | Done when |
|---|---|---|
| **P0** | Repo, blueprint, diagrams, ADRs | You approve this document |
| **P1** | Langflow 1.13.2 in `.venv`; spike proving retry cycles + parallel join on the canvas; `governance` and `contracts` ported with tests; `platform_core.claude` with fake-LLM tests | Spike flow runs; tests ≥ 90% coverage |
| **P2** | Custom nodes (§4); stage pattern sub-flow; Stage 1 URS on canvas; ledger | URS stage runs live once the API key exists |
| **P3** | Stages 2–5 with A6 ∥ A7 | Leave-app sample passes offline with the fake LLM |
| **P4** | A8, A9, isolated executor (D3) | Generated tests run in isolation; review stop rule works |
| **P5** | A0 Planner, A10 DevOps, Budget Gate, Run Summary with cost | One live end-to-end run, cost recorded |
| **P6** | Flow lint (V10) in CI, README install guide, troubleshooting | Clean CI on `development`; ready to merge to `main` |

---

## 12. Open decisions for your review

| # | Question | Recommendation |
|---|---|---|
| D1 | One model for all agents, or Sonnet 5.5 for authors + Opus 5.5 for checkers? | Start with Opus 5.5 everywhere (quality first), measure cost in P5, then decide |
| D2 | Keep the PoC's generated-app stack (FastAPI + SQLite + plain JS) or move UI to React? | Keep for P1–P5; React as a `patterns/` option later |
| D3 | Executor isolation | Windows Sandbox locally |
| D4 | Run budget per run | $5 hard stop per run until measured |
| D5 | Retire Agentic-dev once P5 passes? | Archive it read-only, link from here |
