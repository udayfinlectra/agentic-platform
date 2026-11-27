# Stage S2: URS (implemented)

Blueprint §7.1, [diagram 08](../images/visual/08-urs-stage.svg). Code: [`platform_core/stages/urs.py`](../../platform_core/stages/urs.py).

```
need + context ──► A1 URS Author
                     urs-scope ──► urs-writing ∥ nfr-elicitation      (skill sub-agents, the last two in parallel)
                     merge: URS-001…, OQ-001… (duplicates removed)
                 ──► checks C01–C12 ──fail──► back to A1 with the problems
                 ──► A2 URS Validator ──fail──► back to A1 with the findings
                 ──► G-URS (product owner): approve only with an answer for every open question
                 ──► urs_approved.json, docs/urs.md, memory/S2-urs.md
```

| Part | Where |
|---|---|
| Agent roles | [`agents/a01-urs-author/role.md`](../../agents/a01-urs-author/role.md), [`agents/a02-urs-validator/role.md`](../../agents/a02-urs-validator/role.md) |
| Skill prompts | [`skills/urs-scope`](../../skills/urs-scope/SKILL.md), [`urs-writing`](../../skills/urs-writing/SKILL.md), [`nfr-elicitation`](../../skills/nfr-elicitation/SKILL.md), [`urs-validation`](../../skills/urs-validation/SKILL.md) (each with `skill.yaml`: version, output contract, no tools) |
| Output contracts | [`contracts/urs_scope`, `urs_requirements`, `urs_validation_report`, `urs`](../../contracts) (`.schema.json`); each skill's schema is sent to the LLM as its structured-output format and re-checked on return |
| Checks C01–C12 | [`governance/urs_checks.py`](../../governance/urs_checks.py): contract, title/summary, actors, scope, ≥1 functional, sequential ids, "shall", vague words, measurable NFRs, rationale + acceptance hint, open-question ids, duplicates |
| Agent → skill mapping | `agents/<id>/skills.yaml`, enforced by [`platform_core/skills.py`](../../platform_core/skills.py) (unmapped skill or version mismatch is an error) |

**Routes:** the stage calls agents through an `AgentCaller`: in-process through the LLM gateway (`GatewayCaller`) or as Langflow jobs on the agentic-task flow (`LangflowCaller`). Same prompts, same checks either way.

**G-URS:** `URSAnswerGuard` asks the reviewer again (without rerunning the author) if an approval lacks answers; after three tries it becomes "request changes". On approval, `finalize_on_approval` folds the answers into `resolved_questions` and writes the approved URS, `urs.md` and a memory record. The answers are also in the append-only approval record.

**Try it** (calls the configured vendor, costs tokens; needs a key in `.env`):

```powershell
.\.venv\Scripts\python.exe -m platform_core.stages.run_urs --need "Employees request leave; managers approve or reject; HR sees balances" --out runs\try-urs
```

**Tests** ([`tests/test_urs_stage.py`](../../tests/test_urs_stage.py), 20, no network): skill mapping, all 12 checks pass on a good URS and each catches its problem, sub-agent order (scope first, then the two in parallel, then the validator), retry on failed checks and on a validator "fail" with the problems as feedback, E2 after the last attempt, markdown sections, answers required and folded in, a scheduler run where an approval without answers is asked again before S3 starts, and the whole stage through Langflow jobs.

Not yet: W2 delta URS against an existing URS, and a live run with a real vendor (no key yet).
