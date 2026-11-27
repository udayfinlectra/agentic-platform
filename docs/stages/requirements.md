# Stage S3: Requirements (implemented)

Blueprint §7.2. Code: [`platform_core/stages/requirements.py`](../../platform_core/stages/requirements.py).

```
approved URS (urs_approved, with answered questions)
  ──► A3 requirements-analysis: FR-…, NFR-… (each with urs_refs), data entities, API needs, notes
  ──► A3 acceptance-criteria: one sub-agent per batch of FRs, in parallel → AC-… (Given / When / Then)
  ──► trace matrix URS → FR/NFR (computed, not written by the LLM)
  ──► checks R01–R10 ──fail──► back to A3 with the problems (then E2)
  ──► G-REQ (product owner) ──► requirements_approved.json, docs/requirements.md, memory/S3-requirements.md
```

| Part | Where |
|---|---|
| Agent role | [`agents/a03-requirements/role.md`](../../agents/a03-requirements/role.md) |
| Skills | [`requirements-analysis`](../../skills/requirements-analysis/SKILL.md), [`acceptance-criteria`](../../skills/acceptance-criteria/SKILL.md) |
| Contracts | `contracts/requirements_analysis`, `acceptance_criteria` (sent to the LLM), `requirements` (final, with id patterns, `urs_sha256` and `trace`) |
| Checks R01–R10 | [`governance/requirements_checks.py`](../../governance/requirements_checks.py): contract, sequential ids, URS refs exist, **every URS item covered**, **every FR has an AC**, Gherkin parts and no vague "then", measurable NFR metrics, API needs reference real FRs, entity relations resolve, no duplicates |

**Change from the blueprint:** traceability is a deterministic check plus a computed trace matrix instead of an LLM skill, so coverage can never be "approved" by the model's own judgement. A3's skills are therefore requirements-analysis and acceptance-criteria.

**Binding to the URS:** `requirements.urs_sha256` is the hash of the approved URS it was built from, so a later URS change is detectable.

**Tests** ([`tests/test_requirements_stage.py`](../../tests/test_requirements_stage.py), 16, no network): all ten checks pass on good requirements and each catches its problem, the trace matrix, acceptance criteria fanned out in parallel batches, a coverage gap sent back to the analyst with the exact R04 message, E2 when acceptance criteria stay missing, markdown sections, and a full S2 → S3 scheduler run with G-URS (answers) and G-REQ ("request changes", then approve).
