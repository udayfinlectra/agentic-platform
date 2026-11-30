"""What happens after Build when something fails: the bug-fix agent on failing tests (S12) and on a local run that does not
work (S14); no approve while tests fail; send back to Build; no blind retry; the application's own pytest root and entry."""

import json
from types import SimpleNamespace

from governance.architecture_checks import entry_point
from governance.code_checks import check_app_entry
from platform_core import gui_pipeline as N
from platform_core import phases
from platform_core.gates import GateDecision, ScriptedGates
from platform_core.scheduler import RunPlan, RunResult, Scheduler, TaskOutcome
from platform_core.stages.base import FinalFailure, StageFailed
from platform_core.stages.delivery import Delivery, run_delivery_phase
from platform_core.tools import APP_PYTEST_INI, CommandResult, app_pytest_config, pytest_command
from tests import test_delivery as D

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST = "from backend.app.leave.calc import add\n\n\ndef test_ac_099_adds():\n    assert add(2, 3) == 5\n"


def with_fixer(base, fixed_content=FIXED, fix_path="backend/app/leave/calc.py", seen=None):
    """The delivery script plus the bug-fix agent: triage names fix_path, scoped-fix writes fixed_content there."""
    def script(call):
        skill = call.system.split("# Skill: ")[1].split("\n")[0].strip()
        if seen is not None:
            seen.append((skill, call.user))
        if skill == "failure-triage":
            return {"summary": "add subtracts", "root_cause": "add() returns a - b instead of a + b", "fix_files": [fix_path],
                    "fix_plan": ["return a + b"], "regression_risk": "none"}
        if skill == "scoped-fix":
            return {"files": [{"path": fix_path, "content": fixed_content, "purpose": "fix"}], "notes": []}
        return base(call)
    return script


async def with_bug(tmp_path, script):
    store, ws, caller = await D.built(tmp_path, script)
    wt = ws.task_worktree("bug")
    ws.commit_files(wt, [{"path": "backend/app/leave/calc.py", "content": BUGGY}, {"path": "tests/calc/test_calc.py", "content": TEST}],
                    "feat: calc", "r")
    ws.integrate([wt.branch])
    return store, ws, caller


async def test_failing_tests_are_fixed_by_the_bug_fix_agent_and_merged_at_approval(tmp_path):
    seen = []
    store, ws, caller = await with_bug(tmp_path, with_fixer(D.review_script(), seen=seen))
    gates = ScriptedGates()
    result = await run_delivery_phase(Delivery(caller, store, ws, runner=D.FakeDocker(), http_get=lambda u: 200, coverage_threshold=0),
                                      gates, store)
    assert result.status == "completed", result.reason
    report = store.read_artifact("test_report")
    assert report["passed"] and report["fix_commits"] == 1 and report["fix_rounds"][0]["result"] == "kept"
    assert report["fix_branch"] == "feature/initial-setup--testfix"
    assert ws.git("show", "feature/initial-setup:backend/app/leave/calc.py").strip() == FIXED.strip()  # merged at G-TESTRUN
    testrun = next(r for r in gates.requests if r.gate == "G-TESTRUN")
    assert "bug-fix agent: 1 of 1 rounds kept" in testrun.summary and "approve" in testrun.allowed
    triage_input = next(u for s, u in seen if s == "failure-triage")
    assert "test_ac_099_adds" in triage_input and "return a - b" in triage_input  # the failure and the code it names
    assert "Bug-fix agent" in (store.path / "docs" / "test-report.md").read_text(encoding="utf-8")


async def test_tests_still_failing_open_the_gate_without_approve_and_are_not_retried(tmp_path):
    store, ws, caller = await with_bug(tmp_path, with_fixer(D.review_script(), fixed_content=BUGGY.replace("a - b", "a * b")))
    gates = ScriptedGates({"G-TESTRUN": [GateDecision("reject", reviewer="qa", comment="stop here")]})
    delivery = Delivery(caller, store, ws, runner=D.FakeDocker(), http_get=lambda u: 200, coverage_threshold=0, fix_rounds=2)
    result = await run_delivery_phase(delivery, gates, store)
    assert result.status == "rejected"
    testrun = next(r for r in gates.requests if r.gate == "G-TESTRUN")
    assert testrun.allowed == ("request_changes", "send_back", "reject") and "STILL FAILING" in testrun.summary
    report = store.read_artifact("test_report")
    assert not report["passed"] and [r["result"] for r in report["fix_rounds"]] == ["reverted", "reverted"]
    assert report["fix_branch"] is None and "feature/initial-setup--testfix" not in ws.branches()  # nothing kept, nothing left
    assert sum(1 for e in store.events() if e.get("event") == "task_started" and e.get("task") == "test-run") == 1


async def test_send_back_at_g_testrun_ends_the_phase_with_the_tasks_to_redo(tmp_path):
    store, ws, caller = await with_bug(tmp_path, with_fixer(D.review_script(), fixed_content=BUGGY))
    gates = ScriptedGates({"G-TESTRUN": [GateDecision("send_back", reviewer="qa", comment="calc is wrong", data={"tasks": ["be-comp-01"]})]})
    result = await run_delivery_phase(Delivery(caller, store, ws, runner=D.FakeDocker(), http_get=lambda u: 200, coverage_threshold=0,
                                               fix_rounds=1), gates, store)
    assert result.status == "sent_back" and "be-comp-01" in result.reason
    back = store.load_state()["send_back"]
    assert back["gate"] == "G-TESTRUN" and back["tasks"] == ["be-comp-01"] and back["comment"] == "calc is wrong"


class FlakyDocker(D.FakeDocker):
    """`docker compose up` works only once the Dockerfile exposes the port (the bug the local-run fix repairs)."""

    def __call__(self, cmd, cwd, timeout):
        if cmd[0] == "docker" and "up" in cmd:
            self.commands.append(" ".join(cmd))
            ok = "EXPOSE 8000" in (cwd / "Dockerfile").read_text(encoding="utf-8")
            return CommandResult(0 if ok else 1, "", "" if ok else "app exited: nothing listens on 8000")
        return super().__call__(cmd, cwd, timeout)


async def test_local_run_failure_is_fixed_and_merged_before_g_local(tmp_path):
    fixed_dockerfile = 'FROM python:3.13-slim\nRUN useradd app\nUSER app\nEXPOSE 8000\nCMD ["uvicorn","backend.app.main:app"]\n'
    store, ws, caller = await D.built(tmp_path, with_fixer(D.review_script(), fixed_content=fixed_dockerfile, fix_path="Dockerfile"))
    gates = ScriptedGates()
    docker = FlakyDocker()
    result = await run_delivery_phase(Delivery(caller, store, ws, runner=docker, http_get=lambda u: 200, coverage_threshold=0),
                                      gates, store)
    assert result.status == "completed", result.reason
    env = store.read_artifact("local_env")
    assert env["ok"] and env["fixes_merged"] == ["feature/initial-setup--runfix"] and env["fix_rounds"][0]["result"] == "kept"
    assert "EXPOSE 8000" in ws.git("show", "feature/initial-setup:Dockerfile")
    local = next(r for r in gates.requests if r.gate == "G-LOCAL")
    assert "local-run fix(es) by the bug-fix agent" in local.summary


async def test_a_busy_port_is_not_sent_to_the_bug_fix_agent_and_not_retried(tmp_path):
    seen = []
    store, ws, caller = await D.built(tmp_path, with_fixer(D.review_script(), seen=seen))

    class PortTaken(D.FakeDocker):
        def __call__(self, cmd, cwd, timeout):
            if cmd[0] == "docker" and "up" in cmd:
                return CommandResult(1, "", "Bind for 0.0.0.0:8000 failed: port is already allocated")
            return super().__call__(cmd, cwd, timeout)

    result = await run_delivery_phase(Delivery(caller, store, ws, runner=PortTaken(), http_get=lambda u: 200, coverage_threshold=0),
                                      ScriptedGates(), store)
    assert result.status == "failed" and "because of this computer" in result.reason and "not retried" in result.reason
    assert not [s for s, _ in seen if s == "failure-triage"]


# ---- scheduler: no blind retry, gate options, send back, replay ------------------------------------------------


def two_stage_plan():
    return RunPlan.from_dict({"run_id": "p", "work_type": "new_development", "topic_branch": "feature/x", "budget_usd": 10,
                              "stages": [{"name": "S1", "gate": "G-A"}, {"name": "S2", "gate": "G-B"}],
                              "tasks": [{"id": "a1", "stage": "S1", "agent_id": "x"}, {"id": "a2", "stage": "S1", "agent_id": "x"},
                                        {"id": "b1", "stage": "S2", "agent_id": "x", "depends_on": ["a1", "a2"]}]})


async def test_a_failure_marked_final_is_not_retried():
    runs = []

    async def execute(ctx):
        runs.append(ctx.task.id)
        raise FinalFailure("Docker is not running")

    plan = RunPlan.from_dict({"run_id": "p", "work_type": "new_development", "topic_branch": "feature/x", "budget_usd": 10,
                              "stages": [{"name": "S1", "gate": None}], "tasks": [{"id": "a1", "stage": "S1", "agent_id": "x"}]})
    result = await Scheduler(plan, execute, ScriptedGates(), max_attempts=3).run()
    assert result.status == "failed" and runs == ["a1"] and "not retried" in result.reason

    async def flaky(ctx):
        runs.append(ctx.task.id)
        raise StageFailed("transient")
    runs.clear()
    await Scheduler(plan, flaky, ScriptedGates(), max_attempts=3).run()
    assert runs == ["a1", "a1", "a1"]  # an ordinary failure still retries


async def test_gate_options_narrow_the_decisions_and_send_back_ends_the_run(tmp_path):
    from platform_core.runstore import RunStore

    store = RunStore.create(tmp_path / "runs", "p", need="x", work_type="new_development", topic_branch="feature/x")

    async def execute(ctx):
        return TaskOutcome(summary="ok")

    gates = ScriptedGates({"G-A": [GateDecision("send_back", reviewer="me", comment="redo", data={"tasks": []})]})
    options = lambda stage: (("request_changes", "send_back", "reject"), {"suggested_tasks": ["be-1"], "task_problems": {"be-1": "x"}})
    result = await Scheduler(two_stage_plan(), execute, gates, store=store, gate_options=options).run()
    assert gates.requests[0].allowed == ("request_changes", "send_back", "reject") and gates.requests[0].data["suggested_tasks"] == ["be-1"]
    assert result.status == "sent_back"
    assert store.load_state()["send_back"] == {"gate": "G-A", "stage": "S1", "tasks": ["be-1"], "comment": "redo", "reviewer": "me",
                                               "task_problems": {"be-1": "x"}}  # no tasks named: the suggested ones


async def test_replay_reopens_sent_back_tasks_and_resets_a_plan(tmp_path):
    from platform_core.runstore import RunStore

    store = RunStore.create(tmp_path / "runs", "p", need="x", work_type="new_development", topic_branch="feature/x")
    ran, feedback = [], {}

    async def execute(ctx):
        ran.append(ctx.task.id)
        feedback[ctx.task.id] = ctx.feedback
        return TaskOutcome(summary="ok", artifacts={f"out-{ctx.task.id}": {"v": 1}})

    assert (await Scheduler(two_stage_plan(), execute, ScriptedGates(), store=store).run()).status == "completed"
    store.append_event({"event": "tasks_reopened", "run_id": "p", "tasks": ["a2"], "feedback": {"a2": "fix the totals"}})
    ran.clear()
    gates = ScriptedGates()
    assert (await Scheduler(two_stage_plan(), execute, gates, store=store, resume=True).run()).status == "completed"
    assert ran == ["a2"] and feedback["a2"] == "fix the totals"
    assert [r.gate for r in gates.requests] == ["G-A"] and set(gates.requests[0].artifacts) == {"out-a1", "out-a2"}
    store.append_event({"event": "plan_reset", "run_id": "p"})
    ran.clear()
    assert (await Scheduler(two_stage_plan(), execute, ScriptedGates(), store=store, resume=True).run()).status == "completed"
    assert sorted(ran) == ["a1", "a2", "b1"]


async def test_deliver_with_send_back_rebuilds_the_tasks_then_delivers_again(tmp_path, monkeypatch):
    from platform_core.runstore import RunStore
    from platform_core.stages import delivery as delivery_module

    store = RunStore.create(tmp_path / "runs", "run-s", need="x", work_type="new_development", topic_branch="feature/initial-setup")
    store.write_artifact("run_plan_approved", {"run_id": "run-s-build", "tasks": [{"id": "be-comp-01"}, {"id": "ui-comp-03"}]})
    outcomes = iter(["sent_back", "completed"])
    calls = []

    async def fake_delivery(delivery, reviewer, store_, budget_usd=5.0):
        status = next(outcomes)
        calls.append(("deliver", status))
        if status == "sent_back":
            store_.update_state(send_back={"gate": "G-REVIEW", "tasks": ["be-comp-01"], "comment": "rework", "reviewer": "tl",
                                           "task_problems": {"be-comp-01": "REV-001 critical x.py"}})
        return RunResult(status, "r", 1.0, 5.0, {}, {}, 1)

    async def fake_build(store_, ws, caller, reviewer, **kwargs):
        calls.append(("build", None))
        return RunResult("completed", "ok", 1.0, 10.0, {}, {}, 1)

    monkeypatch.setattr(delivery_module, "run_delivery_phase", fake_delivery)
    monkeypatch.setattr(delivery_module, "Delivery", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(phases, "run_build_phase", fake_build)
    ws = SimpleNamespace(topic="feature/initial-setup", rules=SimpleNamespace(task_separator="--", name_max_length=40),
                         git=lambda *a, **k: "")
    result = await phases.deliver_with_send_back(store, ws, object(), ScriptedGates())
    assert result.status == "completed" and calls == [("deliver", "sent_back"), ("build", None), ("deliver", "completed")]
    reopened = next(e for e in store.events() if e["event"] == "tasks_reopened")
    assert reopened["run_id"] == "run-s-build" and reopened["tasks"] == ["be-comp-01"]
    assert "rework" in reopened["feedback"]["be-comp-01"] and "REV-001" in reopened["feedback"]["be-comp-01"]
    assert any(e["event"] == "plan_reset" and e["run_id"] == "run-s-delivery" for e in store.events())
    assert store.load_state().get("send_back") is None


# ---- the application's own pytest, folder and entry -----------------------------------------------------------


def test_app_tests_run_rooted_in_the_app_not_in_a_parent_folder(tmp_path):
    import subprocess

    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = "-p no:does_not_exist --strict-config"\n',
                                             encoding="utf-8")
    app = tmp_path / "runs" / "r1" / "app"
    (app / "backend" / "app").mkdir(parents=True)
    (app / "backend" / "app" / "main.py").write_text("app = 'ok'\n", encoding="utf-8")
    (app / "tests" / "my-comp").mkdir(parents=True)
    (app / "tests" / "my-comp" / "test_a.py").write_text("from backend.app.main import app\n\n\nasync def test_x():\n    assert app == 'ok'\n",
                                                          encoding="utf-8")
    assert app_pytest_config(app) == APP_PYTEST_INI
    res = subprocess.run(pytest_command(app, "tests"), cwd=app, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout + res.stderr
    (app / "pytest.ini").write_text("[pytest]\npythonpath = .\n", encoding="utf-8")
    assert app_pytest_config(app) == app / "pytest.ini"  # the application's own settings win


def test_new_products_are_created_outside_the_platform_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTIC_APPS_DIR", raising=False)
    inside = N.default_repo({"run_id": "run-9", "runs_dir": N.DEFAULT_RUNS})
    assert inside == str(N.ROOT.parent / "agentic-apps" / "run-9")
    assert N.default_repo({"run_id": "run-9", "runs_dir": str(tmp_path / "runs")}) == str(tmp_path / "runs" / "run-9" / "app")
    monkeypatch.setenv("AGENTIC_APPS_DIR", str(tmp_path / "apps"))
    assert N.default_repo({"run_id": "run-9", "runs_dir": N.DEFAULT_RUNS}) == str(tmp_path / "apps" / "run-9")


def test_k10_the_entry_owner_must_write_the_entry():
    arch = {"app_entry": {"module": "backend.app.core.main", "object": "app", "component_id": "COMP-05"},
            "components": [{"id": "COMP-05", "kind": "backend", "module_path": "backend/app/core/"},
                           {"id": "COMP-04", "kind": "middleware", "module_path": "backend/app/middleware/"}]}
    entry = entry_point(arch)
    assert entry["target"] == "backend.app.core.main:app" and entry["file"] == "backend/app/core/main.py"
    assert entry["routers"] == [{"file": "backend/app/core/router.py", "module": "backend.app.core.router"}]
    assert entry["middleware"] == [{"path": "backend/app/middleware/", "module": "backend.app.middleware"}]
    ok = {"files": [{"path": "backend/app/core/main.py", "content": "from fastapi import FastAPI\n\napp: FastAPI = FastAPI()\n"}]}
    assert check_app_entry(ok, entry).ok
    assert "does not define `app`" in check_app_entry({"files": [{"path": "backend/app/core/main.py", "content": "x = 1\n"}]}, entry).problems[0]
    assert "write the application entry" in check_app_entry({"files": []}, entry).problems[0]
    assert entry_point({})["target"] == "backend.app.main:app"  # architectures from before app_entry


def test_run_page_and_gate_cards_offer_send_back_and_flag_a_stale_playground(tmp_path):
    from platform_core.inbox.gate_cards import GATE_CARDS_JS
    from platform_core.inbox.outputs_page import OUTPUTS_PAGE as PAGE

    assert 'send_back: "Send back to Build"' in GATE_CARDS_JS and "data.tasks" in GATE_CARDS_JS
    assert 'id="lfnews"' in PAGE and "Reload Langflow" in PAGE and "fillRuns(runs)" in PAGE


def test_phase_usage_counts_the_whole_phase_after_a_resume(tmp_path):
    from platform_core.runstore import RunStore

    store = RunStore.create(tmp_path / "runs", "run-u", need="x", work_type="new_development", topic_branch="")
    rows = [{"run_id": "run-u-build", "ts": "2026-11-29T10:00:00", "cost_usd": 5.0, "usage": {"input_tokens": 10, "output_tokens": 5}},
            {"run_id": "run-u-build", "ts": "2026-11-29T12:00:00", "cost_usd": 1.0, "usage": {"input_tokens": 1, "output_tokens": 1}},
            {"run_id": "run-u-delivery", "ts": "2026-11-29T12:00:00", "cost_usd": 9.0}]
    (tmp_path / "runs" / "ledger.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    text = N.phase_usage(store, "build", since="2026-11-29T11:00:00")
    assert "$6.00" in text and "this time" in text and "$1.00" in text
    assert "this time" not in N.phase_usage(store, "build")


def test_failure_triage_reads_the_files_a_failure_names():
    from platform_core.stages.autofix import AutoFixer, safe_path

    tracked = ["backend/app/leave/calc.py", "backend/app/core/main.py", "tests/calc/test_calc.py"]
    text = 'File "/app/backend/app/core/main.py", line 3\nFAILED tests.calc.test_calc::test_ac_099_adds'
    assert AutoFixer.named_in(text, tracked) == ["backend/app/core/main.py", "tests/calc/test_calc.py"]
    assert safe_path("backend/app/x.py") and not safe_path("../x.py") and not safe_path("C:/x.py") and not safe_path(".git/config")



def test_published_documents_never_overwrite_the_projects_own(tmp_path):
    from platform_core.runstore import RunStore
    from platform_core.workspace import Workspace

    store = RunStore.create(tmp_path / "runs", "run-d", need="x", work_type="enhancement", topic_branch="feature/initial-setup")
    (store.path / "docs" / "architecture").mkdir(parents=True)
    (store.path / "docs" / "architecture" / "overview.md").write_text("# Run architecture\n", encoding="utf-8")
    (store.path / "docs" / "urs.md").write_text("# URS\n", encoding="utf-8")
    ws = Workspace(tmp_path / "app", tmp_path / "wt", "feature/initial-setup")
    ws.init_new("Existing product")
    (ws.repo / "docs" / "architecture").mkdir(parents=True)
    (ws.repo / "docs" / "architecture" / "overview.md").write_text("# Hand-written\n", encoding="utf-8")
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "docs: our architecture")
    assert N.publish_docs(store, ws, "design approved") == ["docs/agentic/architecture/overview.md", "docs/urs.md"]
    assert (ws.repo / "docs" / "architecture" / "overview.md").read_text(encoding="utf-8") == "# Hand-written\n"
    (store.path / "docs" / "urs.md").write_text("# URS v2\n", encoding="utf-8")
    assert N.publish_docs(store, ws, "again") == ["docs/urs.md"]  # its own earlier copy is updated in place
