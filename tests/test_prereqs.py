"""Prerequisites setup (stage P): check, auto install (fake runner, nothing really installed) and the manual PowerShell steps."""

import shutil

import pytest

from platform_core import prereqs as P
from platform_core.langflow.flows import BUGFIX_FLOW, PIPELINE_FLOW, pipeline_flow

KNOWN_CHECKS = {"python", "packages", "file", "env", "env_any", "tool", "writable", "command"}
KNOWN_AUTO = {"winget", "pip_tools", "pip_platform", "docker_pull", "copy", "mkdir", "start", "none"}


def test_catalog_is_complete_and_never_automates_secrets_or_admin_steps():
    items = P.catalog()
    keys = {i.key for i in items}
    assert {"python", "venv", "env_file", "llm_key", "git", "docker", "docker_running", "terraform", "trivy", "k6", "checkov"} <= keys
    for i in items:
        assert i.phase in P.PHASES and i.manual, i.key
        assert set(i.check) & KNOWN_CHECKS and set(i.auto) & KNOWN_AUTO, i.key
    by_key = {i.key: i for i in items}
    for secret in ("llm_key", "langflow_signin", "gh_auth", "git_identity", "wsl"):
        assert "none" in by_key[secret].auto, secret  # secrets, accounts, personal data, admin + restart: manual only
    assert by_key["docker"].auto.get("admin") is True


def test_phase_scope_is_cumulative():
    items = P.catalog()
    design = {i.key for i in P.in_scope(items, "design")}
    release = {i.key for i in P.in_scope(items, "release")}
    assert "llm_key" in design and "docker" not in design and "terraform" not in design
    assert {"llm_key", "docker", "terraform"} <= release and len(P.in_scope(items, "all")) == len(items)


class FakeRunner:
    """Commands succeed when the tool is 'installed'; winget / pip / docker pull install it."""

    def __init__(self, installed=()):
        self.installed, self.calls = set(installed), []

    def __call__(self, cmd, timeout):
        self.calls.append(cmd)
        if cmd[0] == "winget":
            self.installed.add(cmd[cmd.index("--id") + 1])
            return 0, "Successfully installed"
        if cmd[0] == "docker" and cmd[1] == "pull":
            self.installed.add(cmd[2])
            return 0, "pulled"
        if cmd[0] == "terraform":
            return (0, "Terraform v1.17.2") if "Hashicorp.Terraform" in self.installed else (127, "terraform not found")
        if cmd[0] == "git":
            return (0, "git version 2.56.1") if "Git.Git" in self.installed else (127, "git not found")
        return 127, f"{cmd[0]} not found"


def items(*keys):
    return [i for i in P.catalog() if i.key in keys]


def test_report_lists_missing_items_with_their_powershell_steps(tmp_path):
    pre = P.Prereqs(runner=FakeRunner(), env={}, root=tmp_path)
    results = {r.key: r for r in pre.report("all", items("git", "terraform", "llm_key", "env_file"))}
    assert results["git"].status == "missing" and results["git"].steps[0].startswith("winget install --id Git.Git")
    assert results["llm_key"].status == "missing" and not results["llm_key"].automatable and "notepad .env" in results["llm_key"].steps[0]
    assert [r.key for r in P.blocking(list(results.values()), "design")] == ["env_file", "llm_key", "git"]
    md = P.markdown(list(results.values()), "manual")
    assert "```powershell" in md and "winget install --id Hashicorp.Terraform --exact" in md and "python.exe -m platform_core.prereqs" in md


def test_auto_installs_what_it_can_and_leaves_secrets_to_you(tmp_path):
    (tmp_path / ".env.example").write_text("ANTHROPIC_API_KEY=\n", encoding="utf-8")
    runner = FakeRunner()
    pre = P.Prereqs(runner=runner, env={}, root=tmp_path)
    results = {r.key: r for r in pre.setup("all", "auto", items("git", "terraform", "llm_key", "env_file", "docker"))}
    assert results["git"].status == "installed" and results["terraform"].status == "installed"
    assert results["env_file"].status == "installed" and (tmp_path / ".env").exists()  # copied from the example, no values
    assert results["llm_key"].status == "manual" and results["llm_key"].steps  # a secret is never automated
    assert results["docker"].status == "manual" and "administrator" in results["docker"].detail
    winget = [c for c in runner.calls if c[0] == "winget"]
    assert all("--accept-package-agreements" in c and "--silent" in c for c in winget)
    assert {c[c.index("--id") + 1] for c in winget} == {"Git.Git", "Hashicorp.Terraform"}  # never Docker Desktop (admin)


def test_auto_reports_a_failed_install(tmp_path):
    def broken(cmd, timeout):
        return (1, "No package found matching input criteria") if cmd[0] == "winget" else (127, "not found")

    [r] = P.Prereqs(runner=broken, env={}, root=tmp_path).setup("all", "auto", items("terraform"))
    assert r.status == "failed" and "No package found" in r.detail and r.steps


def test_other_installers(tmp_path):
    runner = FakeRunner()
    pre = P.Prereqs(runner=runner, env={}, root=tmp_path, tools_venv=tmp_path / "tools")
    target = tmp_path / "state"
    state = P.Item("state_dir", "state", "release", True, {"writable": str(target)}, {"mkdir": str(target)}, ["New-Item ..."])
    assert pre.check(state)[0] is False and pre.install(state)[0] == "installed" and pre.check(state)[0] is True
    zap = items("zap")[0]
    assert pre.install(zap) == ("installed", "docker image zaproxy/zap-stable")
    venv_python = tmp_path / "tools" / ("Scripts" if shutil.which("cmd") else "bin")
    venv_python.mkdir(parents=True)
    (venv_python / ("python.exe" if shutil.which("cmd") else "python")).write_text("", encoding="utf-8")
    status, detail = pre.install(items("bandit")[0])
    assert any(c[1:4] == ["-m", "pip", "install"] for c in runner.calls if len(c) > 3)
    assert status in ("installed", "failed") and "bandit" in (detail + str(runner.calls))


def test_env_checks_read_names_never_values(tmp_path):
    pre = P.Prereqs(runner=FakeRunner(), env={"ANTHROPIC_API_KEY": "sk-ant-secret-value"}, root=tmp_path)
    [r] = pre.report("design", items("llm_key"))
    assert r.status == "ok" and "sk-ant" not in r.detail


@pytest.mark.parametrize("name", [PIPELINE_FLOW, BUGFIX_FLOW])
def test_flows_run_prerequisites_before_s1(name):
    flow = pipeline_flow(name)
    edges = {(e["source"], e["target"]) for e in flow["data"]["edges"]}
    assert ("settings", "prereqs") in edges and ("prereqs", "s1") in edges and ("settings", "s1") not in edges
    settings = next(n for n in flow["data"]["nodes"] if n["id"] == "settings")["data"]["node"]["template"]
    assert settings["prereq_mode"]["options"] == ["Check only", "Auto install", "Manual steps"]


def test_command_output_is_readable(tmp_path):
    """wsl.exe writes UTF-16 (a NUL after every letter when read as UTF-8); a failed command's reason is on stderr."""
    import sys

    code, out = P.run([sys.executable, "-c", "import sys; sys.stdout.write(''.join(c + chr(0) for c in 'Default'))"])
    assert code == 0 and out == "Default"
    code, out = P.run([sys.executable, "-c", "import sys; print('[]'); sys.stderr.write('Error: No such image: zap'); sys.exit(1)"])
    assert code == 1 and out == "Error: No such image: zap"
    code, out = P.run([sys.executable, "-c", "import os; print(os.environ.get('WSL_UTF8'))"])
    assert out == "1"
