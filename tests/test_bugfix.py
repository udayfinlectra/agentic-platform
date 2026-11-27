"""W3 bug fix and W4 hot fix on a real git repo with a real pytest run: the failing test must fail first, then pass."""

import json

from governance.git_naming import GitRules
from platform_core.gates import GateDecision, ScriptedGates
from platform_core.runstore import RunStore
from platform_core.stages.bugfix import BugFix, fix_agent, run_fix_phase
from platform_core.stages.callers import GatewayCaller
from platform_core.workspace import Workspace
from tests import test_requirements_stage as R

RULES = GitRules.load()
BUGGY = "def remaining(balance: int, days: int) -> int:\n    return balance - days\n"
FIXED = ("def remaining(balance: int, days: int) -> int:\n    if days > balance:\n        raise ValueError('not enough leave')\n"
         "    return balance - days\n")
FAILING_TEST = ("import pytest\n\nfrom leave.balance import remaining\n\n\ndef test_balance_never_goes_negative():\n"
                "    with pytest.raises(ValueError):\n        remaining(2, 5)\n")
PASSING_TEST = "from leave.balance import remaining\n\n\ndef test_ok():\n    assert remaining(5, 2) == 3\n"


def repo(tmp_path):
    ws = Workspace(tmp_path / "leave-app", tmp_path / "wt", "feature/initial-setup", RULES)
    ws.init_new("Leave app")
    (ws.repo / "leave").mkdir()
    (ws.repo / "leave" / "__init__.py").write_text("", encoding="utf-8")
    (ws.repo / "leave" / "balance.py").write_text(BUGGY, encoding="utf-8")
    (ws.repo / "tests").mkdir()
    (ws.repo / "tests" / "test_balance.py").write_text(PASSING_TEST, encoding="utf-8")
    (ws.repo / "conftest.py").write_text("", encoding="utf-8")  # repo root on sys.path for the tests
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "feat: balance")
    for branch in ("development", "main"):
        ws.git("checkout", "-q", branch)
        ws.git("merge", "-q", "feature/initial-setup")
    return ws


def bundle(path, content):
    return {"files": [{"path": path, "content": content, "purpose": ""}], "notes": []}


def script(tests=(FAILING_TEST,), fixes=(FIXED,), work_type="bug_fix", fix_files=("leave/balance.py",), seen=None):
    tests, fixes = list(tests), list(fixes)

    def run(call):
        if seen is not None:
            seen.append((call.system.split("# Skill: ")[1].split("\n")[0], call.user))
        if "# Skill: codebase-mapping" in call.system:
            return {"overview": "leave balance library", "modules": [{"path": "leave", "purpose": "balances", "relevance": "bug"}],
                    "conventions": [], "risks": []}
        if "# Skill: work-classification" in call.system:
            return {"work_type": work_type, "name": "leave balance negative", "summary": "Balance can go below zero.",
                    "scope_in": ["balance check"], "scope_out": [], "affected_modules": ["leave"], "risks": [], "questions": []}
        if "# Skill: reproduce-bug" in call.system:
            return bundle("tests/test_bug_negative_balance.py", tests.pop(0) if len(tests) > 1 else tests[0])
        if "# Skill: root-cause-analysis" in call.system:
            return {"summary": "remaining() accepts more days than the balance", "root_cause": "no check that days <= balance",
                    "fix_files": list(fix_files), "fix_plan": ["raise ValueError when days exceed the balance"], "regression_risk": "low"}
        if "# Skill: scoped-fix" in call.system:
            return bundle("leave/balance.py", fixes.pop(0) if len(fixes) > 1 else fixes[0])
        raise AssertionError(call.system[:80])
    return run


def setup(tmp_path, llm, hint="bug_fix"):
    ws = repo(tmp_path)
    store = RunStore.create(tmp_path / "runs", "fix-1", need="Leave balance goes negative", work_type=hint, topic_branch="")
    fix = BugFix(GatewayCaller(R.gateway_with(llm)), store, ws.repo, "Leave balance goes negative when booking 5 days with 2 left",
                 hint=hint, worktree_root=tmp_path / "wt")
    return ws, store, fix


async def test_bug_fix_reproduces_then_fixes_on_a_bug_fix_branch(tmp_path):
    seen = []
    ws, store, fix = setup(tmp_path, script(seen=seen))
    reviewer = ScriptedGates()
    result = await run_fix_phase(fix, reviewer, store)
    assert result.status == "completed", result.reason
    assert [r.gate for r in reviewer.requests] == ["G-INTAKE", "G-BUG", "G-FIX"]
    topic = "bug_fix/leave-balance-negative"
    assert store.load_state()["topic_branch"] == topic and fix.ws.topic == topic
    files = fix.ws.files_on_topic()
    assert "tests/test_bug_negative_balance.py" in files
    assert "raise ValueError" in ws.git("show", f"{topic}:leave/balance.py")
    assert ws.git("merge-base", topic, "development") == ws.head("development")  # cut from development
    inv = store.read_artifact("bug_investigation_approved")
    assert inv["fix_agent"] == "a05-backend" and "1 failed" in inv["test_output"]
    assert store.read_artifact("fix")["suite"]["failures"] == 0
    assert (store.path / "docs" / "bug.md").exists() and (store.path / "docs" / "fix.md").exists()
    fix_prompt = next(u for s, u in seen if s == "scoped-fix")
    assert "test_balance_never_goes_negative" in fix_prompt and "no check that days <= balance" in fix_prompt


async def test_a_test_that_passes_does_not_count_as_reproduction(tmp_path):
    seen = []
    _ws, store, fix = setup(tmp_path, script(tests=[PASSING_TEST.replace("test_ok", "test_bug"), FAILING_TEST], seen=seen))
    result = await run_fix_phase(fix, ScriptedGates(), store)
    assert result.status == "completed", result.reason
    retries = [u for s, u in seen if s == "reproduce-bug"]
    assert len(retries) == 2 and "does not reproduce the bug" in retries[1]


async def test_a_fix_that_still_fails_goes_back_to_the_agent(tmp_path):
    seen = []
    llm = script(fixes=[BUGGY.replace("balance - days", "balance - days  # unchanged"), FIXED], seen=seen)
    _ws, store, fix = setup(tmp_path, llm)
    result = await run_fix_phase(fix, ScriptedGates(), store)
    assert result.status == "completed", result.reason
    assert "still fails after the fix" in [u for s, u in seen if s == "scoped-fix"][1]


async def test_hot_fix_starts_from_main(tmp_path):
    ws, store, fix = setup(tmp_path, script(work_type="hot_fix"), hint="hot_fix")
    ws.git("checkout", "-q", "development")
    (ws.repo / "NEW_IN_DEV.md").write_text("dev only\n", encoding="utf-8")
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "dev work")
    result = await run_fix_phase(fix, ScriptedGates(), store)
    assert result.status == "completed", result.reason
    assert fix.ws.topic == "hot_fix/leave-balance-negative"
    assert "NEW_IN_DEV.md" not in fix.ws.files_on_topic()  # cut from main, not development
    assert store.read_artifact("intake_approved")["pr_into"] == "main"


async def test_g_intake_cannot_turn_a_fix_run_into_a_feature(tmp_path):
    _ws, store, fix = setup(tmp_path, script())
    reviewer = ScriptedGates({"G-INTAKE": [GateDecision("approve", "lead", data={"work_type": "enhancement"})]})
    result = await run_fix_phase(fix, reviewer, store)
    assert result.status == "failed" and "bug_fix and hot_fix only" in result.reason


def test_fix_agent_choice():
    assert fix_agent(["frontend/src/App.tsx", "frontend/src/app.css"]) == "a07-ui"
    assert fix_agent(["backend/app/x.py", "frontend/src/App.tsx"]) == "a05-backend"
    assert json.dumps(fix_agent([]))
