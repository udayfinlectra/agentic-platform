"""Repository layouts in intake, bug fix, new-repo setup, project memory and enhancement deltas (modular-monorepo, AIMosaic-like)."""

import copy
import json
import os
import subprocess

from governance import layout as L
from governance.git_naming import GitRules
from platform_core.gates import ScriptedGates
from platform_core.layout import LAYOUT_FILE, resolve, save_for_run
from platform_core.memory import MemoryKeeper
from platform_core.phases import workspace_for
from platform_core.runstore import RunStore
from platform_core.stages.bugfix import BugFix, bug_test_folder, run_fix_phase
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.delta import architecture_delta, delta_summary
from platform_core.stages.intake import IntakeStage, check_intake, inspect_repo, layout_components
from platform_core.workspace import APP_PYTEST_INI, IDENTITY, Workspace
from tests import test_bugfix as B
from tests import test_intake_delta as I
from tests import test_requirements_stage as R

RULES = GitRules.load()
MODULAR = L.load_profile("modular-monorepo")
DEFAULT = L.load_profile(L.DEFAULT)
MODULES = ["chat", "gateway", "governance", "identity", "rag", "safety", "wallet"]


def _git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env={**os.environ, **IDENTITY})


def _write(root, rel, text="# placeholder\n"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def mosaic(tmp_path):
    """An AIMosaic-like scaffold: 500+ README / CLAUDE placeholders, modules/<m>/src/<m>/ and apps/api/src/api/, two code files,
    and one module (wallet) that has only placeholders and sorts after the first 400 files."""
    root = tmp_path / "AIMosaic"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    for name in ("README.md", "CLAUDE.md", "CONTRIBUTING.md", ".editorconfig", "docs/adr/ADR-0001.md", ".github/pull_request_template.md"):
        _write(root, name)
    for area in ("apps", "config", "db", "evals", "infra"):  # 550 placeholders that sort before modules/
        for i in range(110):
            _write(root, f"{area}/area-{i:03d}/README.md")
    for m in MODULES:
        for folder in ("", "src/", f"src/{m}/", f"src/{m}/api/", f"src/{m}/service/", "tests/", "tests/unit/", "tests/boundary/"):
            _write(root, f"modules/{m}/{folder}README.md")
        _write(root, f"modules/{m}/CLAUDE.md")
    _write(root, "apps/api/src/api/README.md")
    _write(root, "apps/api/src/api/main.py", "from fastapi import FastAPI\napp = FastAPI()\n")
    _write(root, "modules/identity/src/identity/service/users.py", "def find(user_id):\n    return None\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "scaffold")
    return root


# ---- intake ---------------------------------------------------------------------------------------


def test_intake_counts_every_file_and_ignores_placeholders_under_the_modular_layout(tmp_path):
    root = mosaic(tmp_path)
    facts = inspect_repo(root, RULES)  # no run overlay: the layout is detected from the repository (modules/*/src/, apps/api/src/)
    assert facts["layout"]["name"] == "modular-monorepo" and "modules/{module}/src/{package}/" in facts["layout"]["summary"]
    assert "modules/identity/src/identity/" in facts["layout"]["component_folders"]["backend"]
    assert facts["file_count"] > 600 and len(facts["files"]) == 400 and len(facts["all_files"]) == facts["file_count"]
    assert facts["product_files"] == 2  # apps/api/src/api/main.py and the identity service; README / CLAUDE placeholders are not product
    assert facts["files"][:2] == ["apps/api/src/api/main.py", "modules/identity/src/identity/service/users.py"]  # product files first
    assert not any(f.startswith("modules/wallet/") for f in facts["files"])  # beyond what the agents are shown ...

    stage = IntakeStage(GatewayCaller(R.gateway_with(lambda c: None)))
    intake = stage.assemble(I.classification(affected_modules=["modules/wallet", "modules/identity/src/identity/"], risks=[]), None, facts)
    results = {r.id: r for r in check_intake(intake, facts, RULES, intake["topic_branch"])}
    assert results["N04"].ok, results["N04"].problems  # ... yet N04 finds it in the full file list
    missing = stage.assemble(I.classification(affected_modules=["modules/payments"], risks=[]), None, facts)
    assert not {r.id: r for r in check_intake(missing, facts, RULES, missing["topic_branch"])}["N04"].ok

    assert inspect_repo(root, RULES, layout=DEFAULT)["product_files"] > 500  # the default layout counts nested placeholders


async def test_intake_agents_get_the_layout_in_task_context(tmp_path):
    root = mosaic(tmp_path)
    seen = []

    def script(call):
        seen.append(call.user)
        if "# Skill: codebase-mapping" in call.system:
            return {"overview": "AIMosaic scaffold", "modules": [{"path": "modules/identity/src/identity/", "purpose": "users",
                                                                  "relevance": "login"}], "conventions": [], "risks": []}
        return I.classification(work_type="enhancement", affected_modules=["modules/identity"], risks=[])

    intake, attempts, _, calls = await IntakeStage(GatewayCaller(R.gateway_with(script))).run("Add SSO login", inspect_repo(root, RULES))
    assert attempts == 1 and intake["affected_modules"] == ["modules/identity"]
    assert calls[0].startswith("a13-context/codebase-mapping@1.0.1") and "a11-intake/work-classification@1.0.1" in calls[1]
    assert all("<task_context>" in u and '"name": "modular-monorepo"' in u and "modules/identity/src/identity/" in u for u in seen)


# ---- bug fix ----------------------------------------------------------------------------------------


def test_bug_test_folder_follows_the_layout():
    files = ["modules/identity/src/identity/service/users.py", "modules/wallet/src/wallet/balance.py", "apps/api/src/api/main.py",
             "apps/web/features/chat/src/App.tsx"]
    derived = layout_components(MODULAR, files)
    assert {(c["kind"], c["module_path"]) for c in derived} == {
        ("backend", "modules/identity/src/identity/"), ("backend", "modules/wallet/src/wallet/"),
        ("frontend", "apps/web/features/chat/src/")}
    folder, comp = bug_test_folder(MODULAR, derived, ["modules/wallet"])
    assert folder == "modules/wallet/tests/" and comp["module_path"] == "modules/wallet/src/wallet/"
    assert bug_test_folder(MODULAR, derived, ["modules/identity/src/identity/service/users.py"])[0] == "modules/identity/tests/"
    assert bug_test_folder(MODULAR, derived, ["apps/web/features/chat"]) == ("apps/api/tests/", None)  # not Python: first test path
    arch = [{"id": "COMP-01", "name": "Identity", "kind": "backend", "module_path": "modules/identity/src/identity/"}]
    assert bug_test_folder(MODULAR, arch, ["modules/identity"])[0] == "modules/identity/tests/"

    # python-web-v1: tests/ without an architecture (as before layouts), the component's tests/<slug>/ with one
    plain = layout_components(DEFAULT, ["backend/app/leave/routes.py"])
    assert bug_test_folder(DEFAULT, plain, ["backend/app/leave"]) == ("tests/", None)
    leave = [{"id": "COMP-01", "name": "Leave requests", "kind": "backend", "module_path": "backend/app/leave/"}]
    assert bug_test_folder(DEFAULT, leave, ["backend/app/leave"])[0] == "tests/leave-requests/"


WALLET_TEST = ("import pytest\n\nfrom wallet.balance import remaining\n\n\ndef test_balance_never_goes_negative():\n"
               "    with pytest.raises(ValueError):\n        remaining(2, 5)\n")


def modular_repo(tmp_path):
    ws = Workspace(tmp_path / "mosaic", tmp_path / "wt", "feature/initial-setup", RULES)
    ws.init_new("AIMosaic", layout=MODULAR)
    _write(ws.repo, "apps/api/src/api/__init__.py", "")
    _write(ws.repo, "modules/wallet/src/wallet/__init__.py", "")
    _write(ws.repo, "modules/wallet/src/wallet/balance.py", B.BUGGY)
    _write(ws.repo, "modules/wallet/tests/unit/test_balance.py", B.PASSING_TEST.replace("from leave.", "from wallet."))
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "feat: wallet")
    for branch in ("development", "main"):
        ws.git("checkout", "-q", branch)
        ws.git("merge", "-q", "feature/initial-setup")
    return ws


async def test_bug_fix_on_a_modular_repo_tests_in_the_module_and_imports_by_package(tmp_path):
    ws = modular_repo(tmp_path)
    seen, fix_files = [], [["modules/wallet/tests/unit/test_balance.py"], ["modules/wallet/src/wallet/balance.py"]]

    def llm(call):
        skill = call.system.split("# Skill: ")[1].split("\n")[0]
        seen.append((skill, call.user))
        if skill == "codebase-mapping":
            return {"overview": "wallet module", "modules": [], "conventions": [], "risks": []}
        if skill == "work-classification":
            return {"work_type": "bug_fix", "name": "wallet balance negative", "summary": "Balance can go below zero.",
                    "scope_in": ["balance check"], "scope_out": [], "affected_modules": ["modules/wallet"], "risks": [], "questions": []}
        if skill == "reproduce-bug":
            return B.bundle("modules/wallet/tests/unit/test_bug_negative_balance.py", WALLET_TEST)
        if skill == "root-cause-analysis":
            return {"summary": "remaining() accepts more days than the balance", "root_cause": "no check that days <= balance",
                    "fix_files": fix_files.pop(0), "fix_plan": ["raise ValueError when days exceed the balance"], "regression_risk": "low"}
        if skill == "scoped-fix":
            return B.bundle("modules/wallet/src/wallet/balance.py", B.FIXED)
        raise AssertionError(skill)

    store = RunStore.create(tmp_path / "runs", "fix-1", need="Wallet balance goes negative", work_type="bug_fix", topic_branch="")
    fix = BugFix(GatewayCaller(R.gateway_with(llm)), store, ws.repo, "Balance goes negative when spending 5 with 2 left",
                 worktree_root=tmp_path / "wt")
    result = await run_fix_phase(fix, ScriptedGates(), store)
    assert result.status == "completed", result.reason
    inv = store.read_artifact("bug_investigation_approved")
    assert inv["failing_test"] == "modules/wallet/tests/unit/test_bug_negative_balance.py" and "1 failed" in inv["test_output"]
    assert store.read_artifact("fix")["suite"] == {"tests": 2, "failures": 0, "errors": 0}  # the module's own tests ran too
    assert (store.path / "overrides" / "layout.yaml").exists() and fix.layout()["name"] == "modular-monorepo"  # kept with the run

    reproduce = next(u for s, u in seen if s == "reproduce-bug")
    ctx = json.loads(reproduce.split("<task_context>\n")[1].split("\n</task_context>")[0])["layout"]
    assert ctx["test_file"] == "modules/wallet/tests/unit/test_bug_<short_name>.py" and ctx["component"]["package"] == "wallet"
    assert "modules/wallet/src" in ctx["pythonpath"] and ctx["allowed_test_folders"] == ["modules/wallet/tests/", "apps/api/tests/", "tests/"]
    retried = [u for s, u in seen if s == "reproduce-bug"][1]
    assert "fix_files must be existing files outside the test folders" in retried  # a test file is not a fix file


# ---- new repository, memory, delta ------------------------------------------------------------------


def test_init_new_writes_the_layout_file_and_pytest_ini_for_the_modular_layout(tmp_path):
    ws = Workspace(tmp_path / "new", tmp_path / "wt", "feature/initial-setup", RULES)
    ws.init_new("AIMosaic", layout={**MODULAR, "source": "chosen in Run Settings"})
    assert (ws.repo / LAYOUT_FILE).read_text(encoding="utf-8") == "extends: modular-monorepo\n"
    ini = (ws.repo / "pytest.ini").read_text(encoding="utf-8")
    assert "\ntestpaths = apps/api/tests tests\n" in ini and "\npythonpath = apps/api/src packages/shared-py/src\n" in ini
    assert LAYOUT_FILE in ws.files_on_topic() and resolve(None, ws.repo)[0]["name"] == "modular-monorepo"

    plain = Workspace(tmp_path / "plain", tmp_path / "wt2", "feature/initial-setup", RULES)
    plain.init_new("Leave app", layout=DEFAULT)
    assert not (plain.repo / LAYOUT_FILE).exists()
    assert (plain.repo / "pytest.ini").read_text(encoding="utf-8") == APP_PYTEST_INI.read_text(encoding="utf-8")  # unchanged


def test_workspace_for_creates_the_repo_with_the_runs_layout(tmp_path):
    store = RunStore.create(tmp_path / "runs", "run-1", work_type="new_development", topic_branch="feature/initial-setup")
    save_for_run(store, MODULAR, "chosen in Run Settings")
    ws = workspace_for(store, tmp_path / "AIMosaic", worktree_root=tmp_path / "wt")
    assert (ws.repo / LAYOUT_FILE).read_text(encoding="utf-8") == "extends: modular-monorepo\n"


def test_memory_flush_pins_a_non_default_layout_once(tmp_path):
    pinned = {**MODULAR, "memory": True}  # a non-default layout that keeps project memory in the repository
    store = RunStore.create(tmp_path / "runs", "run-7", work_type="enhancement", topic_branch="feature/sso")
    ws = Workspace(tmp_path / "repo", tmp_path / "wt", "feature/sso", RULES)
    ws.init_new("AIMosaic")  # created before layouts: no layout file
    ws.ensure_topic()
    store.write_artifact("architecture_approved", {
        "stack": {"backend": "fastapi"}, "layout": pinned, "endpoints": [], "data_model": [], "threats": [],
        "components": [{"id": "COMP-01", "name": "Identity", "kind": "backend", "module_path": "modules/identity/src/identity/",
                        "responsibility": "users"}]})
    assert MemoryKeeper(store).flush(ws)
    assert ws.git("show", f"{ws.topic}:{LAYOUT_FILE}") == "extends: modular-monorepo"
    arch = json.loads(ws.git("show", f"{ws.topic}:.agentic/memory/architecture.json"))
    assert arch["layout"]["name"] == "modular-monorepo"
    assert "Repository layout: modular-monorepo" in ws.git("show", f"{ws.topic}:.agentic/memory/architecture.md")

    (ws.repo / LAYOUT_FILE).write_text("extends: modular-monorepo\n# kept as the repository has it\n", encoding="utf-8")
    ws.git("commit", "-q", "-am", "own layout")
    MemoryKeeper(store).flush(ws)
    assert "kept as the repository has it" in ws.git("show", f"{ws.topic}:{LAYOUT_FILE}")  # an existing file is never replaced


def test_memory_false_commits_nothing_under_agentic(tmp_path):
    store = RunStore.create(tmp_path / "runs", "run-8", work_type="enhancement", topic_branch="feature/sso")
    ws = Workspace(tmp_path / "repo", tmp_path / "wt", "feature/sso", RULES)
    ws.init_new("AIMosaic", layout=MODULAR)
    ws.ensure_topic()
    store.write_artifact("architecture_approved", {
        "stack": {"backend": "fastapi"}, "layout": MODULAR, "endpoints": [], "data_model": [], "threats": [],
        "components": [{"id": "COMP-01", "name": "Identity", "kind": "backend", "module_path": "modules/identity/src/identity/",
                        "responsibility": "users"}]})
    before = set(ws.git("ls-tree", "-r", "--name-only", ws.topic).splitlines())
    MemoryKeeper(store).flush(ws)
    files = ws.git("ls-tree", "-r", "--name-only", ws.topic).splitlines()
    assert not [f for f in files if f.startswith(".agentic/memory/")]  # modular-monorepo (AIMosaic): memory: false
    assert set(files) == before  # the flush commits nothing


def test_delta_reports_a_layout_change():
    comp = {"id": "COMP-01", "name": "Identity", "kind": "backend", "module_path": "modules/identity/src/identity/",
            "responsibility": "users", "depends_on": []}
    current = {"components": [comp], "endpoints": [], "data_model": []}  # from before layouts: the default
    new = {**copy.deepcopy(current), "layout": MODULAR}
    delta = architecture_delta(current, new)
    assert delta["layout_changed"] and delta["layout"] == {"from": "python-web-v1", "to": "modular-monorepo"}
    assert not delta["no_change"] and "repository layout changed from python-web-v1 to modular-monorepo" in delta_summary(delta)
    same = architecture_delta({**current, "layout": MODULAR}, new)
    assert not same["layout_changed"] and same["no_change"]
