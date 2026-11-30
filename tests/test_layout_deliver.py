"""Deliver in the modular-monorepo layout (AIMosaic, ADR-0001): the packaging files where the layout puts them, every docker
compose call with the layout's compose file and the repository as project directory, pytest collecting modules/<m>/tests/ with
the import roots on its pythonpath (a real pytest run), bandit leaving the layout's test folders out, and the bug-fix agent
guarding the layout's tests and reading code under every import root. The platform default keeps today's commands."""

import importlib.util
import json
import shlex
import sys
from pathlib import Path
from types import SimpleNamespace

from governance import layout as L
from platform_core import tools as T
from platform_core.runstore import RunStore
from platform_core.scheduler import TaskContext, TaskSpec
from platform_core.stages import delivery as delivery_module
from platform_core.stages.autofix import AutoFixer
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.delivery import Delivery
from platform_core.tools import CommandResult, default_runner, pytest_command, run_pytest, run_scanners
from platform_core.workspace import Workspace
from tests import test_build_stages as B
from tests import test_requirements_stage as R

MONO = L.load_profile("modular-monorepo")
DOCKERFILE = 'FROM python:3.13-slim\nRUN useradd app\nUSER app\nCMD ["uvicorn","api.main:app"]\n'
COMPOSE = ("services:\n  api:\n    build: {context: ., dockerfile: infra/docker/api.Dockerfile}\n    ports: ['8000:8000']\n"
           "    depends_on: [db]\n  db:\n    image: postgres:16\n    ports: ['5432:5432']\n")
FILES = {
    "modules/gateway/src/gateway/__init__.py": "",
    "modules/gateway/src/gateway/service/__init__.py": "",
    "modules/gateway/src/gateway/service/calc.py": "def add(a, b):\n    return a + b\n",
    "modules/gateway/tests/unit/test_calc.py": "from gateway.service.calc import add\n\n\ndef test_ac_001_adds():\n"
                                               "    assert add(2, 3) == 5\n",
    "modules/gateway/tests/boundary/test_security.py": "from gateway.service.calc import add\n\n\ndef test_sec_test_001_rejects():\n"
                                                       "    assert add(-1, 1) == 0\n",
    "apps/api/src/api/__init__.py": "",
    "apps/api/src/api/main.py": "app = 'api'\n",
    "tests/contract/gateway/test_entry.py": "from api.main import app\n\n\ndef test_the_api_entry_imports():\n    assert app == 'api'\n",
}
PACKAGING = {"infra/docker/api.Dockerfile": DOCKERFILE, "infra/local/compose.yaml": COMPOSE}


def mono_arch():
    return {"layout": MONO, "stack": {"name": "python-web-v1", "backend": "FastAPI"},
            "components": [{"id": "COMP-01", "name": "Gateway", "kind": "backend", "module_path": "modules/gateway/src/gateway/"}],
            "app_entry": {"component_id": "COMP-01"}, "endpoints": [], "threats": [{"id": "THR-001", "test_id": "SEC-TEST-001"}],
            "deployment": {"services": [{"name": "api", "image": "", "ports": ["8000:8000"], "env_vars": ["DATABASE_URL"]},
                                        {"name": "db", "image": "postgres:16", "ports": ["5432:5432"], "env_vars": []}]}}


def write(root: Path, files: dict[str, str]) -> None:
    for path, content in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(content, encoding="utf-8")


class Docker:
    """Docker stand-in. Records every compose call with its folder; `up` works once the layout's Dockerfile exposes the port
    (when asked); pytest really runs; other tools (trivy, k6, ...) are reported as not installed."""

    def __init__(self, need_expose=False):
        self.compose, self.pytest, self.need_expose = [], [], need_expose

    def __call__(self, cmd, cwd, timeout):
        if cmd[0] == sys.executable:
            self.pytest.append(cmd)
            return default_runner(cmd, cwd, timeout)
        if cmd[0] != "docker":
            return CommandResult(127, "", "not installed in this test")
        if cmd[1] == "compose":
            self.compose.append((cmd, Path(cwd)))
        if cmd[1] == "image":
            return CommandResult(1, "", "No such image")
        if "up" in cmd:
            ok = not self.need_expose or "EXPOSE 8000" in (Path(cwd) / "infra/docker/api.Dockerfile").read_text(encoding="utf-8")
            return CommandResult(0 if ok else 1, "", "" if ok else "api exited: nothing listens on 8000")
        if "images" in cmd:
            return CommandResult(0, json.dumps([{"Repository": "runm-api", "Tag": "latest"}]), "")
        return CommandResult(0, "", "")


def skill_of(call) -> str:
    return call.system.split("# Skill: ")[1].split("\n")[0].strip()


def mono_delivery(tmp_path, monkeypatch, script=None, docker=None, files=None, **kwargs):
    """A monorepo topic with the gateway module, its tests and the API entry, and a Delivery for it (Docker is 'running')."""
    monkeypatch.setattr(delivery_module, "docker_available", lambda runner: (True, "29.9.3"))
    store = RunStore.create(tmp_path / "runs", "run-m", work_type="new_development", topic_branch="feature/initial-setup")
    store.write_artifact("architecture_approved", mono_arch())
    store.write_artifact("openapi", {"paths": {"/api/gateway": {"get": {}}}})
    ws = Workspace(tmp_path / "repo", tmp_path / "wt", "feature/initial-setup", B.RULES)
    ws.init_new("AI Mosaic", MONO)
    wt = ws.task_worktree("seed")
    ws.commit_files(wt, [{"path": p, "content": c} for p, c in (files or FILES).items()], "feat: gateway module", "run-m")
    ws.integrate([wt.branch])
    ws.remove_worktree(wt)
    caller = GatewayCaller(R.gateway_with(script or (lambda call: None)))
    delivery = Delivery(caller, store, ws, runner=docker or Docker(), http_get=lambda url: 200, coverage_threshold=0, **kwargs)
    return store, ws, delivery


def ctx(task="t", stage="S12", feedback=None):
    return TaskContext("run-m", TaskSpec(task, stage, "a"), 1, feedback)


def compose_flags(cmd, cwd):
    """-f and --project-directory of one docker compose call."""
    return cmd[cmd.index("-f") + 1], Path(cmd[cmd.index("--project-directory") + 1]), cwd


# ---- tools: pytest and bandit ---------------------------------------------------------------------------------


def test_pytest_command_gives_the_pythonpath_absolute_quoted_and_after_the_apps_own(tmp_path):
    repo = tmp_path / "my repo"
    repo.mkdir()
    assert "-o" not in pytest_command(repo, "tests")  # nothing given: the command as it always was
    (repo / "pytest.ini").write_text("[pytest]\npythonpath = apps/api/src\n", encoding="utf-8")
    cmd = pytest_command(repo, "x", pythonpath=["modules/gateway/src", "apps/api/src"])
    value = cmd[cmd.index("-o") + 1]
    assert value.startswith("pythonpath=") and cmd[-1] == "x"
    root = repo.resolve().as_posix()
    # pytest splits the value with shlex: a folder with a space stays one entry; the application's own entries come first
    assert shlex.split(value.removeprefix("pythonpath=")) == [f"{root}/apps/api/src", f"{root}/modules/gateway/src"]
    assert "\\" not in value


def test_the_default_layout_keeps_todays_pytest_and_bandit_commands(tmp_path, monkeypatch):
    repo = tmp_path / "app"
    for folder in ("tests", "backend/app/leave"):
        (repo / folder).mkdir(parents=True)
    default = L.load_profile(L.DEFAULT)
    arch = {"components": [{"id": "C1", "name": "Leave", "kind": "backend", "module_path": "backend/app/leave/"}],
            "app_entry": {"module": "backend.app.leave.main", "object": "app", "component_id": "C1"}}
    setup = L.pytest_setup(default, arch, exists=lambda p: (repo / p).exists())
    assert setup == {"tests": ["tests"], "pythonpath": ["."], "coverage": ["backend"]}
    seen = []

    def runner(cmd, cwd, timeout):
        seen.append(cmd)
        return CommandResult(0, "{}", "")
    run_pytest(repo, runner)
    run_pytest(repo, runner, setup=setup)
    assert seen[0] == seen[1] and "-o" not in seen[0] and "tests" in seen[0]
    if importlib.util.find_spec("pytest_cov"):
        assert seen[0][-3:] == ["tests", "--cov=backend", "--cov-report=json:.coverage.json"]
    assert L.package_scope(default) == ["Dockerfile", "compose.yaml", "requirements.txt", ".env.example", "RELEASE_NOTES.md",
                                        "backend/app/health.py"]
    monkeypatch.setattr(T, "_available", lambda exe, module=None: ["bandit"] if exe == "bandit" else None)
    seen.clear()
    run_scanners(repo, runner)
    run_scanners(repo, runner, ["modules/gateway/tests", "apps/api/tests", "tests"])
    assert seen[0][seen[0].index("-x") + 1] == "./tests,./.venv"
    assert seen[1][seen[1].index("-x") + 1] == "./modules/gateway/tests,./apps/api/tests,./tests,./.venv"


def test_a_real_pytest_run_collects_the_module_tests_with_the_layouts_pythonpath(tmp_path):
    repo = tmp_path / "AI Mosaic"  # a space in the path: each pythonpath entry must stay one path
    write(repo, FILES)
    setup = L.pytest_setup(MONO, mono_arch(), exists=lambda p: (repo / p).exists())
    assert setup == {"tests": ["modules/gateway/tests", "tests"], "pythonpath": ["apps/api/src", "modules/gateway/src"],
                     "coverage": ["modules/gateway/src/gateway"]}
    seen = []
    result = run_pytest(repo, lambda cmd, cwd, t: seen.append(cmd) or default_runner(cmd, cwd, t), setup=setup)
    assert result["exit_code"] == 0 and result["tests"] == 3 and not result["failures"] and not result["errors"], result["output_tail"]
    cmd = seen[0]
    assert "modules/gateway/tests" in cmd and "tests" in cmd
    root = repo.resolve().as_posix()
    assert shlex.split(cmd[cmd.index("-o") + 1].removeprefix("pythonpath=")) == [f"{root}/apps/api/src", f"{root}/modules/gateway/src"]
    if importlib.util.find_spec("pytest_cov"):
        assert "--cov=modules/gateway/src/gateway" in cmd and result["coverage_percent"] == 100.0
    without = run_pytest(repo, default_runner, setup={**setup, "pythonpath": []})  # the import roots are what makes it work
    assert without["exit_code"] != 0


# ---- the bug-fix agent ----------------------------------------------------------------------------------------


def test_the_bug_fix_agent_reads_code_under_every_import_root_and_guards_the_layouts_tests(tmp_path):
    write(tmp_path, FILES)
    wt = SimpleNamespace(path=tmp_path, branch="b", task_id="t")
    tracked = sorted(FILES)
    test = ["modules/gateway/tests/unit/test_calc.py"]
    fixer = AutoFixer(None, None, layout=MONO, arch=mono_arch())
    assert fixer.imported_by(wt, test, tracked) == ["modules/gateway/src/gateway/service/calc.py"]
    assert fixer.imported_by(wt, ["tests/contract/gateway/test_entry.py"], tracked) == ["apps/api/src/api/main.py"]
    assert AutoFixer(None, None).imported_by(wt, test, tracked) == []  # the default layout has no such import root
    removed = {"files": [{"path": test[0], "content": "def test_other():\n    assert True\n", "purpose": ""}]}
    assert "test_ac_001_adds was removed or renamed" in fixer.guard_tests(wt, removed)[0]


# ---- Deliver: package, local run, test run, security, rebase ------------------------------------------------------


async def test_package_writes_and_checks_the_layouts_packaging_files(tmp_path, monkeypatch):
    seen = []

    def script(call):
        seen.append(call.user)
        if skill_of(call) == "dockerize":
            files = {**PACKAGING, "apps/api/requirements.txt": "fastapi\nuvicorn\n", "config/env/api/.env.example": "DATABASE_URL=\n"}
            return {"files": [{"path": p, "content": c, "purpose": ""} for p, c in files.items()], "notes": []}
        return {"files": [{"path": "docs/releases/RELEASE_NOTES.md", "content": "# Release\n", "purpose": ""}], "notes": []}

    docker = Docker()
    store, _ws, delivery = mono_delivery(tmp_path, monkeypatch, script, docker)
    outcome = await delivery.package(ctx("package", "S13"))
    info = outcome.artifacts["package"]
    assert info["compose_config"] == "valid" and "docs/releases/RELEASE_NOTES.md" in info["files"]
    context = json.loads(seen[0].split("<context>\n")[1].split("\n</context>")[0])
    assert context["packaging"]["dockerfile"] == "infra/docker/api.Dockerfile" and context["layout"] == "modular-monorepo"
    assert context["pythonpath"] == ["apps/api/src", "modules/gateway/src"]
    assert sorted(context["file_scope"]) == ["apps/api/requirements.txt", "config/env/api/.env.example", "docs/releases/RELEASE_NOTES.md",
                                             "infra/docker/api.Dockerfile", "infra/local/compose.yaml"]
    (cmd, cwd), = docker.compose
    compose, project_dir, cwd = compose_flags(cmd, cwd)
    assert compose == "infra/local/compose.yaml" and project_dir == cwd and cmd[-2:] == ["config", "-q"]

    arch = store.read_artifact("architecture_approved")
    root_names = {"files": [{"path": "Dockerfile", "content": DOCKERFILE, "purpose": ""},
                            {"path": "compose.yaml", "content": COMPOSE, "purpose": ""}], "notes": []}
    text = json.dumps(delivery.check_package(root_names, arch))
    for expected in ("Dockerfile is outside the file scope", "P infra/docker/api.Dockerfile is missing",
                     "P infra/local/compose.yaml is missing", "P config/env/api/.env.example is missing"):
        assert expected in text, expected
    bad = {"files": [{"path": "infra/local/compose.yaml", "content": "services:\n  web: {ports: ['9000:8000']}\n", "purpose": ""},
                     {"path": "config/env/api/.env.example", "content": "DATABASE_URL=postgres://x\n", "purpose": ""}], "notes": []}
    text = json.dumps(delivery.check_package(bad, arch))
    for expected in ("infra/local/compose.yaml has no service 'api'", "infra/local/compose.yaml has unexpected service 'web'",
                     "config/env/api/.env.example must not contain a value for DATABASE_URL"):
        assert expected in text, expected


async def test_local_run_compose_calls_name_the_layouts_file_and_the_fix_reads_the_layouts_dockerfile(tmp_path, monkeypatch):
    fixed = DOCKERFILE.replace("CMD", "EXPOSE 8000\nCMD")
    seen = []

    def script(call):
        skill = skill_of(call)
        seen.append((skill, call.user))
        if skill == "failure-triage":
            return {"summary": "port not exposed", "root_cause": "the image exposes no port", "regression_risk": "none",
                    "fix_files": ["infra/docker/api.Dockerfile"], "fix_plan": ["EXPOSE 8000"]}
        return {"files": [{"path": "infra/docker/api.Dockerfile", "content": fixed, "purpose": "fix"}], "notes": []}

    docker = Docker(need_expose=True)
    _store, ws, delivery = mono_delivery(tmp_path, monkeypatch, script, docker, files={**FILES, **PACKAGING})
    outcome = await delivery.local_env(ctx("local-env", "S14"))
    env = outcome.artifacts["local_env"]
    assert env["ok"] and env["fixes_merged"] == ["feature/initial-setup--runfix"]
    assert "EXPOSE 8000" in ws.git("show", "feature/initial-setup:infra/docker/api.Dockerfile")
    triage = next(u for s, u in seen if s == "failure-triage")
    assert "useradd app" in triage and "infra/local/compose.yaml" in triage  # the layout's packaging files are read
    assert delivery._local_images() == ["runm-api:latest"]
    delivery.http_get, delivery.health_tries = (lambda url: 503), 1
    assert not (await delivery._run_check(ws.repo, "runm")).ok  # up, no answer: the application's logs are read
    delivery.on_stage_approved("S14c", None)
    subcommands = []
    for cmd, cwd in docker.compose:
        compose, project_dir, cwd = compose_flags(cmd, cwd)
        assert compose == "infra/local/compose.yaml" and project_dir == cwd, cmd
        subcommands.append(cmd[cmd.index("--project-directory") + 2])
    assert {"up", "down", "logs", "images"} <= set(subcommands)


async def test_test_run_security_test_and_rebase_use_the_layouts_test_folders(tmp_path, monkeypatch):
    docker = Docker()
    _store, ws, delivery = mono_delivery(tmp_path, monkeypatch, docker=docker, fix_rounds=0)
    outcome = await delivery.test_run(ctx("test-run", "S12"))
    report = outcome.artifacts["test_report"]
    assert report["passed"] and report["tests"] == 3, report.get("output_tail")
    assert "modules/gateway/tests" in docker.pytest[0] and "-o" in docker.pytest[0]
    security = await delivery.security_test(ctx("security-test", "S14a"))
    assert security.artifacts["security_report"]["threat_tests_missing"] == []  # found under modules/gateway/tests/boundary/
    ws.git("checkout", "-q", ws.rules.integration)
    (ws.repo / "NOTES.md").write_text("moved on\n", encoding="utf-8")
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "docs: notes")
    rebase = delivery.rebase_and_retest(ws.rules.integration)
    assert rebase["status"] == "rebased" and rebase["tests"] == 3 and rebase["failures"] == 0
    assert "modules/gateway/tests" in docker.pytest[-1]
