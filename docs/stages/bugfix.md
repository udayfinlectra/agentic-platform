# W3 bug fix and W4 hot fix

```
S1 Intake ──► G-INTAKE ──► S2b Bug investigation ──► G-BUG ──► S7b Scoped fix ──► G-FIX ──► deliver (S11–S15)
```

| Stage | What happens | Gate |
|---|---|---|
| S1 Intake | As in design (`docs/stages/intake.md`); the approved work type must stay `bug_fix` or `hot_fix` | G-INTAKE (product owner / tech lead) |
| S2b Bug investigation | **A14 reproduce-bug** writes one test under `tests/`; the platform commits it on `<topic>--investigate` and runs it: it must **fail** (pytest exit 1). A passing test or a collection error goes back to the agent. **A14 root-cause-analysis** names the root cause, the files to change (existing, outside `tests/`) and a fix plan | **G-BUG**; on approval the failing test is merged into the topic |
| S7b Scoped fix | **A5** (or **A7** when every file is UI) `scoped-fix` may change only the approved files (K02 scope check). The platform runs the failing test (must pass now) and the whole suite (must stay green) on `<topic>--fix` | **G-FIX**; on approval the fix is merged into the topic |

Then `python -m platform_core.phases deliver --run-id <same id> --repo <repo>` runs review, tests, package, local run,
security, performance and the PR. The PR body shows the root cause and the reproducing test.

**W4 hot fix** (`--hot`): the topic is `hot_fix/<name>` cut from `main`; the PR goes to `main` only. After the PR, A15 records
the branch in `state.json` → `open_hotfix_backmerges`; every later Intake shows it until it is merged into `development` by hand.

The delivery stages need the deployment view: a fix run takes it from the project memory (`architecture.json`). A repo without
memory stops at S13 with that message.

```powershell
.\.venv\Scripts\python.exe -m platform_core.phases fix --run-id fix-0001 --repo D:\GIT\leave-app --bug "Booking 5 days with 2 left makes the balance negative"
```

Code: `platform_core/stages/bugfix.py`. Tests: `tests/test_bugfix.py` (real git and real pytest runs).
