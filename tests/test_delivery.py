"""Delivery phase S11–S15 on a real git repo built by the build phase. pytest really runs; Docker and HTTP are faked."""

import json

import pytest

from platform_core.gates import GateDecision, ScriptedGates
from platform_core.scheduler import Scheduler
from platform_core.stages.build import build_executor, integrate_on_approval
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.delivery import Delivery, delivery_plan, run_delivery_phase
from platform_core.tools import CommandResult, default_runner
from tests import test_build_stages as B
from tests import test_requirements_stage as R
from tests import test_urs_stage as U


class FakeDocker:
    """Docker engine stand-in; every other command really runs."""

    def __init__(self, up_ok=True, docker_ok=True):
        self.commands, self.up_ok, self.docker_ok = [], up_ok, docker_ok

    def __call__(self, cmd, cwd, timeout):
        if cmd[0] != "docker":
            return default_runner(cmd, cwd, timeout)
        self.commands.append(" ".join(cmd))
        if cmd[1] == "info":
            return CommandResult(0 if self.docker_ok else 1, "29.9.3\n" if self.docker_ok else "", "" if self.docker_ok else "not running")
        if cmd[1] == "image":
            return CommandResult(1, "", "No such image")
        if "up" in cmd:
            return CommandResult(0 if self.up_ok else 1, "", "" if self.up_ok else "build failed")
        return CommandResult(0, "", "")


def review_script(findings=None):
    def script(call):
        skill = call.system.split("# Skill: ")[1].split("\n")[0].strip()
        if skill in ("code-review", "security-review", "traceability-check"):
            return {"findings": (findings or {}).get(skill, []), "summary": f"{skill} ok"}
        if skill == "dockerize":
            return {"files": [
                {"path": "Dockerfile", "content": "FROM python:3.13-slim\nRUN useradd app\nUSER app\nCMD [\"uvicorn\",\"backend.app.main:app\"]\n", "purpose": ""},
                {"path": "compose.yaml", "content": "services:\n  app:\n    build: .\n    ports: ['8000:8000']\n    depends_on: [db]\n"
                                                    "  db:\n    image: postgres:16\n    ports: ['5432:5432']\n", "purpose": ""},
                {"path": ".env.example", "content": "DATABASE_URL=\nSESSION_SECRET=\nPOSTGRES_PASSWORD=\n", "purpose": ""},
                {"path": "backend/app/health.py", "content": "def health():\n    return {'ok': True}\n", "purpose": ""}], "notes": []}
        if skill == "release-notes":
            return {"files": [{"path": "RELEASE_NOTES.md", "content": "# Release\n\nLeave requests.\n", "purpose": ""}], "notes": []}
        return B.make_script()[0](call)
    return script


async def built(tmp_path, script):
    store, ws, plan, stage, _ = await B.build_setup(tmp_path)
    store.write_artifact("urs_approved", R.APPROVED_URS)
    store.write_artifact("openapi", {"paths": {"/api/leave-requests": {"get": {}}, "/api/leave-requests/{id}": {"get": {}}}})
    result = await Scheduler(plan, build_executor(stage), ScriptedGates(), store=store, max_parallel=4,
                             on_stage_approved=integrate_on_approval(store, ws, plan)).run()
    assert result.status == "completed"
    caller = GatewayCaller(R.gateway_with(script))
    return store, ws, caller


def test_delivery_plan_shape():
    plan = delivery_plan("r", "new_development", "feature/x", 5)
    assert [(s.name, s.gate) for s in plan.stages] == [("S11", "G-REVIEW"), ("S12", "G-TESTRUN"), ("S13", "G-PACKAGE"), ("S14", None),
                                                       ("S14a", "G-SECURITY"), ("S14b", "G-PERF"), ("S14c", "G-LOCAL"), ("S15", "G-PR")]
    deps = {t.id: t.depends_on for t in plan.tasks}
    assert deps["security-test"] == ("local-env",) and deps["perf-test"] == ("local-env",)  # parallel after the app is up


async def test_delivery_end_to_end(tmp_path):
    store, ws, caller = await built(tmp_path, review_script())
    docker = FakeDocker()
    delivery = Delivery(caller, store, ws, runner=docker, http_get=lambda url: 200, coverage_threshold=0)
    reviewer = ScriptedGates({"G-REVIEW": [GateDecision("approve", reviewer="tl")]})
    result = await run_delivery_phase(delivery, reviewer, store)
    assert result.status == "completed", result.reason

    review = store.read_artifact("review_report")
    assert {s["tool"]: s["status"] for s in review["scanners"]} == {"bandit": "not_run", "semgrep": "not_run", "gitleaks": "not_run"}
    tests = store.read_artifact("test_report")
    assert tests["tests"] >= 3 and tests["failures"] == 0  # generated tests really ran with pytest
    assert {"Dockerfile", "compose.yaml", ".env.example", "RELEASE_NOTES.md"} <= set(ws.files_on_topic())
    assert store.read_artifact("local_env")["ok"] and any("up -d --build" in c for c in docker.commands)
    assert any(c.endswith("down -v") for c in docker.commands)  # stopped after G-LOCAL
    assert store.read_artifact("security_report")["dast"]["status"] == "not_run"
    assert store.read_artifact("perf_report")["targets"][0]["id"] == "NFR-001"
    pr = store.read_artifact("pull_request")
    assert pr["status"] == "not_pushed" and "push disabled" in pr["reason"] and "FR-001" in pr["body"]
    for doc in ("review.md", "test-report.md", "pr.md"):
        assert (store.path / "docs" / doc).exists()


async def test_critical_security_finding_blocks_with_e3(tmp_path):
    finding = {"severity": "critical", "category": "security", "file": "backend/app/leave/router.py", "line": 3,
               "issue": "approve endpoint has no role check", "suggestion": "add require_role('manager')", "requirement_ids": []}
    store, ws, caller = await built(tmp_path, review_script({"security-review": [finding]}))
    result = await run_delivery_phase(Delivery(caller, store, ws, runner=FakeDocker(), http_get=lambda u: 200, coverage_threshold=0),
                                      ScriptedGates(), store)
    assert result.status == "failed" and "E3" in result.reason and "no role check" in result.reason


async def test_critical_findings_cannot_be_waived(tmp_path):
    finding = {"severity": "critical", "category": "correctness", "file": "x.py", "line": 1, "issue": "data loss", "suggestion": "fix",
               "requirement_ids": []}
    store, ws, caller = await built(tmp_path, review_script({"code-review": [finding]}))
    reviewer = ScriptedGates({"G-REVIEW": [GateDecision("approve", data={"waivers": {"REV-001": "later"}})]})
    result = await run_delivery_phase(Delivery(caller, store, ws, runner=FakeDocker(), http_get=lambda u: 200, coverage_threshold=0),
                                      reviewer, store)
    assert result.status == "failed" and "cannot be waived" in result.reason


async def test_local_run_refuses_without_docker_e4(tmp_path):
    store, ws, caller = await built(tmp_path, review_script())
    result = await run_delivery_phase(Delivery(caller, store, ws, runner=FakeDocker(docker_ok=False), http_get=lambda u: 200,
                                               coverage_threshold=0), ScriptedGates(), store)
    assert result.status == "failed" and "E4" in result.reason and "Docker" in result.reason


async def test_failing_generated_tests_fail_the_test_run(tmp_path):
    store, ws, caller = await built(tmp_path, review_script())
    wt = ws.task_worktree("broken-test")
    ws.commit_files(wt, [{"path": "tests/test_broken.py", "content": "def test_breaks():\n    assert 1 == 2\n"}], "test: broken", "r")
    ws.integrate([wt.branch])
    result = await run_delivery_phase(Delivery(caller, store, ws, runner=FakeDocker(), http_get=lambda u: 200, coverage_threshold=0),
                                      ScriptedGates(), store)
    assert result.status == "failed" and "test run failed" in result.reason and "test_breaks" in result.reason


async def test_package_checks_compose_against_the_architecture(tmp_path):
    store, ws, caller = await built(tmp_path, review_script())
    delivery = Delivery(caller, store, ws)
    arch = store.read_artifact("architecture_approved")
    bad = {"files": [{"path": "compose.yaml", "content": "services:\n  web:\n    ports: ['9000:8000']\n", "purpose": ""},
                     {"path": ".env.example", "content": "SESSION_SECRET=abc123\n", "purpose": ""}], "notes": []}
    problems = delivery.check_package(bad, arch)
    text = json.dumps(problems)
    for expected in ("Dockerfile is missing", "no service 'app'", "unexpected service 'web'", "missing DATABASE_URL",
                     "must not contain a value for SESSION_SECRET"):
        assert expected in text, expected


@pytest.mark.parametrize("push,expected", [(False, "push disabled"), (True, "no 'origin' remote")])
async def test_pr_is_not_pushed_without_permission_or_remote(tmp_path, push, expected):
    store, ws, caller = await built(tmp_path, review_script())
    from platform_core.scheduler import TaskContext, TaskSpec

    delivery = Delivery(caller, store, ws, push=push)
    outcome = await delivery.pull_request(TaskContext("r", TaskSpec("pull-request", "S15", "w1"), 1, None))
    assert outcome.artifacts["pull_request"]["status"] == "not_pushed" and expected in outcome.artifacts["pull_request"]["reason"]
    assert U.NEED  # keep fixture import used
