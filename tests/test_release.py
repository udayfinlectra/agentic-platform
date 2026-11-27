"""Release phase S16–S19: infra / CI-CD checks, and full runs on a real git repo. Terraform, Docker and HTTP are faked;
nothing is downloaded or applied."""

import json
from pathlib import Path

import pytest

from governance.cicd_checks import check_workflows
from governance.git_naming import GitRules
from governance.infra_checks import check_terraform, destructive_changes, plan_summary
from governance.urs_checks import failures
from platform_core.gates import GateDecision, ScriptedGates
from platform_core.runstore import RunStore
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.release import Release, load_config, run_release_phase
from platform_core.tools import CommandResult
from platform_core.workspace import Workspace
from tests import test_architecture_stage as A
from tests import test_requirements_stage as R

DEPLOY = A.DEPLOY

VERSIONS = """terraform {
  required_version = ">= 1.6"
  required_providers {
    docker = {
      source  = "kreuzwerker/docker"
      version = "~> 3.0"
    }
  }
  backend "local" {}
}
"""
VARIABLES = """variable "database_url" {
  type = string
}

variable "session_secret" {
  type      = string
  sensitive = true
}

variable "postgres_password" {
  type      = string
  sensitive = true
}
"""
MAIN = """provider "docker" {}

resource "docker_network" "app" {
  name = "leave-app"
}

resource "docker_image" "app" {
  name = "leave-app:local"
  build {
    context = "${path.root}/.."
  }
}

resource "docker_image" "db" {
  name = "postgres:16"
}

resource "docker_container" "app" {
  name  = "leave-app"
  image = docker_image.app.image_id
  env   = ["DATABASE_URL=${var.database_url}", "SESSION_SECRET=${var.session_secret}"]
  ports {
    internal = 8000
    external = 8000
  }
  networks_advanced {
    name = docker_network.app.name
  }
}

resource "docker_container" "db" {
  name  = "leave-db"
  image = docker_image.db.image_id
  env   = ["POSTGRES_PASSWORD=${var.postgres_password}"]
  ports {
    internal = 5432
    external = 5432
  }
}
"""
OUTPUTS = 'output "app_url" {\n  value = "http://127.0.0.1:8000"\n}\n'
GOOD_TF = [("infra/versions.tf", VERSIONS), ("infra/variables.tf", VARIABLES), ("infra/main.tf", MAIN), ("infra/outputs.tf", OUTPUTS)]

GOOD_CI = """name: ci
on:
  pull_request:
    branches: [development, main]
  push:
    branches: [development]
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.13"
      - run: pip install -r requirements.txt ruff pytest pytest-cov bandit
      - run: ruff check .
      - run: pytest --cov=backend
      - run: bandit -r backend
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: docker build -t app:ci .
"""


def bundle(files):
    return {"files": [{"path": p, "content": c, "purpose": ""} for p, c in files], "notes": []}


def edit(files, path, old, new):
    return [(p, c.replace(old, new) if p == path else c) for p, c in files]


# ---- T checks ------------------------------------------------------------------------------

def test_good_terraform_passes():
    results = check_terraform(bundle(GOOD_TF), DEPLOY)
    assert [r.id for r in results] == ["T01", "T02", "T03", "T04", "T05", "T06", "T07"]
    assert all(r.ok for r in results), failures(results)


@pytest.mark.parametrize("files,check", [
    (GOOD_TF + [("compose.override.yaml", "x: 1\n")], "T01"),
    (edit(GOOD_TF, "infra/versions.tf", "kreuzwerker/docker", "someone/docker"), "T02"),
    (edit(GOOD_TF, "infra/versions.tf", '      version = "~> 3.0"\n', ""), "T02"),
    (GOOD_TF + [("infra/aws.tf", 'provider "aws" {\n  region = "eu-west-1"\n}\n')], "T02"),
    (edit(GOOD_TF, "infra/versions.tf", 'backend "local" {}', 'backend "s3" {}'), "T03"),
    (edit(GOOD_TF, "infra/versions.tf", 'backend "local" {}', 'backend "local" {\n    path = "state.tfstate"\n  }'), "T03"),
    (edit(GOOD_TF, "infra/variables.tf", '  type      = string\n  sensitive = true\n}\n\nvariable "postgres_password"',
          '  type      = string\n}\n\nvariable "postgres_password"'), "T04"),
    (edit(GOOD_TF, "infra/variables.tf", "  sensitive = true\n}\n", '  sensitive = true\n  default   = "changeme"\n}\n'), "T04"),
    (GOOD_TF + [("infra/prod.tfvars", 'database_url = "x"\n')], "T04"),
    (edit(GOOD_TF, "infra/main.tf", 'resource "docker_container" "db"', 'resource "docker_container" "database"'), "T05"),
    (edit(GOOD_TF, "infra/main.tf", "external = 8000", "external = 8080"), "T05"),
    (edit(GOOD_TF, "infra/main.tf", '"postgres:16"', '"postgres:latest"'), "T06"),
    (edit(GOOD_TF, "infra/main.tf", '"postgres:16"', '"postgres"'), "T06"),
    (edit(GOOD_TF, "infra/versions.tf", '  required_version = ">= 1.6"\n', ""), "T07"),
])
def test_each_infra_check(files, check):
    assert any(f.startswith(check) for f in failures(check_terraform(bundle(files), DEPLOY)))


def test_destructive_changes_and_summary():
    plan = {"resource_changes": [
        {"address": "docker_container.app", "change": {"actions": ["create"]}},
        {"address": "docker_container.db", "change": {"actions": ["delete", "create"]}},
        {"address": "docker_volume.old", "change": {"actions": ["delete"]}},
        {"address": "docker_network.app", "change": {"actions": ["no-op"]}},
    ]}
    assert destructive_changes(plan) == [{"address": "docker_container.db", "action": "replace"},
                                         {"address": "docker_volume.old", "action": "delete"}]
    assert plan_summary(plan) == {"create": 1, "update": 0, "replace": 1, "delete": 1, "no-op": 1}


# ---- C checks -------------------------------------------------------------------------------

CI = ".github/workflows/ci.yml"


def test_good_workflow_passes():
    results = check_workflows(bundle([(CI, GOOD_CI)]))
    assert [r.id for r in results] == ["C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08"]
    assert all(r.ok for r in results), failures(results)


@pytest.mark.parametrize("content,check", [
    (GOOD_CI.replace("jobs:", "jobs: [unclosed"), "C02"),
    (GOOD_CI.replace("  pull_request:\n    branches: [development, main]\n", ""), "C03"),
    (GOOD_CI.replace("branches: [development, main]", "branches: [main]"), "C03"),
    (GOOD_CI.replace("      - run: bandit -r backend\n", "").replace(" bandit\n", "\n"), "C04"),
    (GOOD_CI.replace("      - run: ruff check .\n", "      - run: ruff check .\n        env:\n          API_KEY: abcdef1234567890\n"), "C05"),
    (GOOD_CI.replace("docker build -t app:ci .", "docker build -t app:ci . && docker push app:ci"), "C06"),
    (GOOD_CI.replace("actions/setup-python@v5", "actions/setup-python@main"), "C07"),
    (GOOD_CI.replace("actions/setup-python@v5", "actions/setup-python"), "C07"),
    (GOOD_CI.replace("permissions:\n  contents: read\n", ""), "C08"),
    (GOOD_CI.replace("  push:\n", "  pull_request_target:\n  push:\n"), "C08"),
])
def test_each_cicd_check(content, check):
    assert any(f.startswith(check) for f in failures(check_workflows(bundle([(CI, content)]))))


def test_workflow_outside_scope_fails():
    assert any(f.startswith("C01") for f in failures(check_workflows(bundle([("ci.yml", GOOD_CI)]))))


# ---- full release runs ----------------------------------------------------------------------

PLAN_OK = {"resource_changes": [{"address": a, "change": {"actions": ["create"]}} for a in
                                ("docker_network.app", "docker_image.app", "docker_image.db", "docker_container.app", "docker_container.db")]}
PLAN_REPLACE = {"resource_changes": [{"address": "docker_container.db", "change": {"actions": ["delete", "create"]}}]}


class FakeTools:
    """Terraform / Docker / linters stand-in. Records commands and what the temporary tfvars held."""

    def __init__(self, plans=None, apply_ok=(True,), installed=("terraform", "docker")):
        self.commands, self.full, self.tfvars_seen = [], [], []
        self.plans = list(plans or [PLAN_OK])
        self.apply_ok = list(apply_ok)
        self.installed = installed

    def __call__(self, cmd, cwd, timeout):
        cwd = Path(cwd)
        self.commands.append((cmd[0], cmd[1] if len(cmd) > 1 else "", str(cwd)))
        self.full.append(" ".join(cmd))
        exe = cmd[0]
        if exe not in self.installed:
            return CommandResult(127, "", f"{exe}: not found")
        if exe == "docker":
            return CommandResult(0, "29.9.3\n", "")
        sub = cmd[1]
        if sub in ("plan", "apply", "destroy"):
            tfvars = cwd / "platform.auto.tfvars.json"
            self.tfvars_seen.append((sub, json.loads(tfvars.read_text(encoding="utf-8")) if tfvars.exists() else None))
        if sub == "init":
            (cwd / ".terraform").mkdir(exist_ok=True)
            (cwd / ".terraform" / "providers.txt").write_text("cache", encoding="utf-8")
            (cwd / ".terraform.lock.hcl").write_text('provider "registry.terraform.io/kreuzwerker/docker" {}\n', encoding="utf-8")
        if sub == "plan":
            (cwd / "tfplan").write_text("binary", encoding="utf-8")
        if sub == "show":
            return CommandResult(0, json.dumps(self.plans.pop(0) if len(self.plans) > 1 else self.plans[0]), "")
        if sub == "output":
            return CommandResult(0, json.dumps({"app_url": {"value": "http://127.0.0.1:8000"}}), "")
        if sub == "apply":
            ok = self.apply_ok.pop(0) if len(self.apply_ok) > 1 else self.apply_ok[0]
            return CommandResult(0 if ok else 1, "", "" if ok else "Error: container exited")
        return CommandResult(0, "", "")

    def ran(self, sub):
        return [c for c in self.commands if c[0] == "terraform" and c[1] == sub]


def agent_script(tf_queue=None, ci_queue=None, seen=None):
    tf_queue = list(tf_queue or [GOOD_TF])
    ci_queue = list(ci_queue or [[(CI, GOOD_CI)]])

    def script(call):
        if seen is not None:
            seen.append(call.user)
        if "# Skill: terraform-authoring" in call.system:
            return bundle(tf_queue.pop(0) if len(tf_queue) > 1 else tf_queue[0])
        if "# Skill: github-actions-authoring" in call.system:
            return bundle(ci_queue.pop(0) if len(ci_queue) > 1 else ci_queue[0])
        raise AssertionError(call.system[:80])
    return script


async def release_setup(tmp_path, tools, script, *, env=None, merged=True, health=200):
    arch, _ = await A.designed()
    store = RunStore.create(tmp_path / "runs", "run-1", work_type="new_development", topic_branch="feature/initial-setup")
    store.write_artifact("architecture_approved", arch)
    ws = Workspace(tmp_path / "leave-app", tmp_path / "wt", "feature/initial-setup", GitRules.load())
    ws.init_new("Leave app")
    (ws.repo / "Dockerfile").write_text("FROM python:3.13-slim\n", encoding="utf-8")
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "feat: app")
    if merged:
        ws.git("checkout", "-q", "development")
        ws.git("merge", "-q", "--no-ff", "-m", "merge topic", ws.topic)
    if env is not None:
        (ws.repo / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
    cfg = load_config()
    cfg["terraform"]["state_dir"] = str(tmp_path / "state")
    cfg["apply"]["health_interval_s"] = 0
    cfg["apply"]["health_attempts"] = 2
    release = Release(GatewayCaller(R.gateway_with(script)), store, ws, ScriptedGates(), runner=tools,
                      http_get=lambda url: health, config=cfg)
    return store, ws, release


FULL_ENV = {"DATABASE_URL": "postgresql://app@db/app", "SESSION_SECRET": "s3cr3t-value", "POSTGRES_PASSWORD": "pg-pass-123"}


def approve(**data):
    return GateDecision("approve", reviewer="lead", data=data)


async def test_both_infra_and_cicd_are_built_planned_applied_and_smoke_tested(tmp_path):
    tools, seen = FakeTools(), []
    missing_db = [(p, c.split('resource "docker_container" "db"')[0] if p == "infra/main.tf" else c) for p, c in GOOD_TF]
    store, ws, release = await release_setup(tmp_path, tools, agent_script(tf_queue=[missing_db, GOOD_TF], seen=seen), env=FULL_ENV)
    reviewer = ScriptedGates({"G-DELIVERY": [approve(scope="both")]})
    result = await run_release_phase(release, reviewer, store)
    assert result.status == "completed", result.reason

    assert [r.gate for r in reviewer.requests] == ["G-DELIVERY", "G-INFRA", "G-CICD", "G-APPLY"] or \
           [r.gate for r in reviewer.requests] == ["G-DELIVERY", "G-CICD", "G-INFRA", "G-APPLY"]
    assert any("T05 services" in u and "no docker_container for service 'db'" in u for u in seen)

    infra_files = ws.git("ls-tree", "-r", "--name-only", "infra/initial-setup").splitlines()
    assert {"infra/main.tf", "infra/versions.tf", "infra/.gitignore", "infra/.terraform.lock.hcl"} <= set(infra_files)
    assert not any(p.endswith(("tfplan", ".tfstate", ".auto.tfvars.json")) or "/.terraform/" in p for p in infra_files)
    assert "Dockerfile" in infra_files  # branched from development, which has the merged code
    assert ws.git("ls-tree", "-r", "--name-only", "cicd/initial-setup").count(".github/workflows/ci.yml") == 1

    # secrets: real values from .env reached plan/apply only through the temporary tfvars file, which is gone
    assert tools.tfvars_seen[0] == ("plan", {"database_url": FULL_ENV["DATABASE_URL"], "session_secret": "s3cr3t-value",
                                             "postgres_password": "pg-pass-123"})
    assert tools.tfvars_seen[-1][0] == "apply"
    assert not list(tmp_path.rglob("platform.auto.tfvars.json"))
    assert "s3cr3t-value" not in "".join(p.read_text(encoding="utf-8", errors="ignore") for p in (tmp_path / "runs").rglob("*") if p.is_file())

    assert str(release.state_file).startswith(str(tmp_path / "state"))  # state outside the repo
    assert all(f"-backend-config=path={release.state_file}" in c for c in tools.full if c.startswith("terraform init"))
    report = store.read_artifact("infra_apply")
    assert report["ok"] and report["url"] == "http://127.0.0.1:8000"
    assert json.loads(release.last_applied_file.read_text(encoding="utf-8"))["commit"] == store.read_artifact("infra")["commit"]
    infra = store.read_artifact("infra")
    assert infra["steps"]["tflint"]["status"] == "not_run" and infra["steps"]["checkov"]["status"] == "not_run"
    assert store.read_artifact("cicd")["actionlint"]["status"] == "not_run"
    assert store.read_artifact("pr-infra")["status"] == "not_pushed"
    assert (store.path / "docs" / "infra.md").exists() and (store.path / "docs" / "pipelines.md").exists()


async def test_skip_asks_only_g_delivery_and_builds_nothing(tmp_path):
    tools = FakeTools()
    store, ws, release = await release_setup(tmp_path, tools, agent_script())
    reviewer = ScriptedGates({"G-DELIVERY": [approve(), approve(scope="skip")]})  # first has no scope -> asked again
    result = await run_release_phase(release, reviewer, store)
    assert result.status == "completed", result.reason
    assert [r.gate for r in reviewer.requests] == ["G-DELIVERY", "G-DELIVERY"]
    assert "Still missing: a valid scope" in reviewer.requests[1].summary
    assert not tools.commands and "infra/initial-setup" not in ws.branches()
    decisions = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((store.path / "approvals").glob("*decision*.json"))]
    assert sum(1 for d in decisions if d.get("reviewer") == "platform") == 3  # G-INFRA, G-CICD, G-APPLY recorded as skipped


async def test_cicd_only_never_touches_terraform(tmp_path):
    tools = FakeTools()
    store, ws, release = await release_setup(tmp_path, tools, agent_script())
    result = await run_release_phase(release, ScriptedGates({"G-DELIVERY": [approve(scope="cicd")]}), store)
    assert result.status == "completed", result.reason
    assert not tools.ran("init") and "cicd/initial-setup" in ws.branches() and "infra/initial-setup" not in ws.branches()


async def test_release_refuses_until_the_topic_is_merged(tmp_path):
    store, _ws, release = await release_setup(tmp_path, FakeTools(), agent_script(), merged=False)
    result = await run_release_phase(release, ScriptedGates(), store)
    assert result.status == "failed" and "not merged into development" in result.reason


async def test_destructive_plan_opens_e6_send_back_then_accept_needs_reason(tmp_path):
    tools, seen = FakeTools(plans=[PLAN_REPLACE, PLAN_REPLACE]), []
    store, _ws, release = await release_setup(tmp_path, tools, agent_script(seen=seen), env=FULL_ENV)
    reviewer = ScriptedGates({"G-DELIVERY": [approve(scope="infra")],
                              "E6": [GateDecision("send_back", reviewer="lead", comment="keep the database"),
                                     GateDecision("accept", reviewer="lead", comment="db has no data yet; recreate is fine")]})
    result = await run_release_phase(release, reviewer, store)
    assert result.status == "completed", result.reason
    assert any("Change the Terraform so existing resources are kept" in u and "keep the database" in u for u in seen)
    e6 = store.read_artifact("infra")["e6"]
    assert e6["reason"].startswith("db has no data") and e6["destructive"][0]["action"] == "replace"
    assert "E6 accepted" in next(r.summary for r in reviewer.requests if r.gate == "G-APPLY")


async def test_e6_stop_ends_the_run_without_apply(tmp_path):
    tools = FakeTools(plans=[PLAN_REPLACE])
    store, _ws, release = await release_setup(tmp_path, tools, agent_script(), env=FULL_ENV)
    reviewer = ScriptedGates({"G-DELIVERY": [approve(scope="infra")], "E6": [GateDecision("stop", reviewer="lead", comment="no")]})
    result = await run_release_phase(release, reviewer, store)
    assert result.status == "failed" and "stopped at E6" in result.reason and not tools.ran("apply")


async def test_missing_env_values_plan_with_placeholders_and_block_the_apply(tmp_path):
    tools = FakeTools()
    store, _ws, release = await release_setup(tmp_path, tools, agent_script(), env={"DATABASE_URL": "postgresql://x"})
    result = await run_release_phase(release, ScriptedGates({"G-DELIVERY": [approve(scope="infra")]}), store)
    assert tools.tfvars_seen[0][1]["session_secret"] == "plan-placeholder"
    assert result.status == "failed" and "SESSION_SECRET" in result.reason and "POSTGRES_PASSWORD" in result.reason
    assert not tools.ran("apply")


async def test_failed_smoke_test_with_no_previous_apply_removes_the_new_resources(tmp_path):
    tools = FakeTools()
    store, _ws, release = await release_setup(tmp_path, tools, agent_script(), env=FULL_ENV, health=503)
    result = await run_release_phase(release, ScriptedGates({"G-DELIVERY": [approve(scope="infra")]}), store)
    assert result.status == "failed" and "removed the new resources" in result.reason
    assert tools.ran("destroy") and not release.last_applied_file.exists()
    assert store.read_artifact("infra_apply")["health"] == 503


async def test_failed_apply_rolls_back_to_the_last_applied_commit(tmp_path):
    tools = FakeTools(apply_ok=(False, True))
    store, ws, release = await release_setup(tmp_path, tools, agent_script(), env=FULL_ENV)
    old = ws.branch_worktree("infra/previous", "development")  # an earlier approved infra commit
    previous = ws.commit_files(old, [{"path": p, "content": c} for p, c in GOOD_TF], "build(infra): previous", "run-0")
    ws.remove_worktree(old)
    release.last_applied_file.parent.mkdir(parents=True, exist_ok=True)
    release.last_applied_file.write_text(json.dumps({"commit": previous, "branch": "infra/initial-setup", "url": ""}), encoding="utf-8")
    result = await run_release_phase(release, ScriptedGates({"G-DELIVERY": [approve(scope="infra")]}), store)
    assert result.status == "failed" and f"rolled back to {previous[:8]}" in result.reason
    assert len(tools.ran("apply")) == 2 and not tools.ran("destroy")


async def test_without_terraform_s17_fails_honestly(tmp_path):
    tools = FakeTools(installed=("docker",))
    store, _ws, release = await release_setup(tmp_path, tools, agent_script(), env=FULL_ENV)
    result = await run_release_phase(release, ScriptedGates({"G-DELIVERY": [approve(scope="infra")]}), store)
    assert result.status == "failed" and "terraform is not installed" in result.reason


# ---- deployment target decided at G-DELIVERY -----------------------------------------------------


async def test_target_defaults_to_local_when_left_blank(tmp_path):
    tools = FakeTools()
    store, _ws, release = await release_setup(tmp_path, tools, agent_script(), env=FULL_ENV)
    reviewer = ScriptedGates({"G-DELIVERY": [approve(scope="infra")]})
    result = await run_release_phase(release, reviewer, store)
    assert result.status == "completed", result.reason
    asked = reviewer.requests[0]
    assert asked.data["default_target"] == "local" and asked.data["available_targets"] == ["local"]
    assert "Choose target: local · cloud (decision.data.target; blank = local)" in asked.summary
    assert "cloud: Cloud provider (not available:" in asked.summary
    decided = store.read_artifact("delivery_scope")
    assert decided["target"] == "local" and decided["target_defaulted"] is True
    assert store.read_artifact("infra")["target"] == "local"


async def test_cloud_is_asked_again_while_not_available(tmp_path):
    store, _ws, release = await release_setup(tmp_path, FakeTools(), agent_script(), env=FULL_ENV)
    reviewer = ScriptedGates({"G-DELIVERY": [approve(scope="both", target="cloud"), approve(scope="both", target="local")]})
    result = await run_release_phase(release, reviewer, store)
    assert result.status == "completed", result.reason
    assert [r.gate for r in reviewer.requests][:2] == ["G-DELIVERY", "G-DELIVERY"]
    assert "cloud is not available yet" in reviewer.requests[1].summary
    assert store.read_artifact("delivery_scope")["target"] == "local"


async def test_cloud_target_runs_once_it_is_enabled_and_skip_needs_no_target(tmp_path):
    from platform_core.stages.release import target_problem

    cfg = load_config()
    assert target_problem(cfg, "local") is None and "not available" in target_problem(cfg, "cloud")
    assert "unknown target" in target_problem(cfg, "moon")
    cfg["targets"]["cloud"]["available"] = True
    assert target_problem(cfg, "cloud") is None
    store, _ws, release = await release_setup(tmp_path, FakeTools(), agent_script())
    reviewer = ScriptedGates({"G-DELIVERY": [approve(scope="skip", target="cloud")]})  # skip: target is irrelevant
    result = await run_release_phase(release, reviewer, store)
    assert result.status == "completed" and len(reviewer.requests) == 1
