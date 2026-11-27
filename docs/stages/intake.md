# S1 Intake + context and W2 enhancement deltas

## S1 Intake (A11, A13) and G-INTAKE

Runs first in the design phase (and in the fix phase). Nothing touches git before G-INTAKE.

1. `inspect_repo()` (no LLM): branches, file tree, detected FastAPI routes, project memory (`.agentic/memory/`), open hot-fix
   back-merges (hot-fix branches recorded in `state.json` that are not merged into `development` yet).
2. **A13 codebase-mapping** (only when the repo has product code): modules, conventions, risks.
3. **A11 work-classification**: work type, branch name, scope in/out, affected modules, risks, questions. A work type given on
   the command line wins; the agent still scopes the work.
4. Checks (no LLM):

| ID | Rule |
|---|---|
| N01 | Work type fits the repo: `new_development` only without product code; enhancement / bug fix / hot fix need a repo |
| N02 | Branch name follows `config/git.yaml` |
| N03 | Branch does not exist yet |
| N04 | Affected modules exist in the repo |
| N05 | Overlap scan: an existing branch sharing two or more words must be mentioned in the risks |

5. **G-INTAKE** (tech lead): may correct `work_type` and `name`. The approved intake sets the run's work type and topic branch,
   writes `docs/intake.md` and `docs/context.md`; the context is given to the URS (design) or bug investigation (fix).

## W2 enhancement deltas

For `--work-type enhancement` on a repo whose memory has `architecture.json` (written by A15 after every run):

- **URS / requirements** describe only the change (the intake context says so).
- **S4 Architect** receives the current architecture (earlier requirement IDs removed) and returns the full updated one,
  keeping ids, module paths, endpoint paths and tables unless the change needs otherwise.
- `architecture_delta()` (no LLM) compares the two: components / endpoints / tables added, changed, removed. A component is
  **affected** when it is new, changed, owns a requirement of this change, or has a new or changed endpoint. G-ARCH shows the delta.
- **S5 Plan** builds only the affected components (`derive_skeleton(arch, only=...)`). Nothing affected = "no change":
  the plan stops with that message so the reviewer rejects or revises at G-ARCH.

Code: `platform_core/stages/intake.py`, `platform_core/stages/delta.py`. Tests: `tests/test_intake_delta.py`.
