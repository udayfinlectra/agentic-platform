"""Release phase S16–S19 with repository layouts: the Terraform folder is the layout's release.infra_dir and CI/CD is only
offered when the layout allows workflows. modular-monorepo (AIMosaic) puts Terraform under infra/terraform/envs/local/ and
never offers or writes .github/workflows; python-web-v1 stays exactly as it was. Terraform, Docker and HTTP are faked."""

import importlib.util
import json
from pathlib import Path

from governance import layout as L
from governance.cicd_checks import check_workflows, workflows_allowed
from governance.git_naming import GitRules
from governance.infra_checks import check_terraform, infra_dir
from governance.urs_checks import failures
from platform_core.gates import GateRequest, ScriptedGates
from platform_core.runstore import RunStore
from platform_core.skills import SkillCatalog
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.release import (
    SCOPES,
    Release,
    ReleaseGates,
    in_scope,
    load_config,
    offered_scopes,
    repo_root_from,
    run_release_phase,
)
from platform_core.workspace import Workspace
from tests import test_architecture_stage as A
from tests import test_release as T
from tests import test_requirements_stage as R

ROOT = Path(__file__).resolve().parents[1]
MONO = L.load_profile("modular-monorepo")
WEB = L.load_profile("python-web-v1")
TF_DIR = "infra/terraform/envs/local/"
MONO_TF = [(p.replace("infra/", TF_DIR, 1), c.replace("${path.root}/..", "${path.root}/../../../..")) for p, c in T.GOOD_TF]
DOCKERFILE = "FROM python:3.13-slim\nWORKDIR /app\n"
COMPOSE = "services:\n  app:\n    build: {context: ., dockerfile: infra/docker/api.Dockerfile}\n"
ENV_EXAMPLE = "DATABASE_URL=\nSESSION_SECRET=\nPOSTGRES_PASSWORD=\n"


def context_of(user: str) -> dict:
    return json.loads(user.split("<context>\n", 1)[1].split("\n</context>", 1)[0])


def infra_only(tf, calls):
    """The W5 agent; any other agent call (W6 CI/CD) fails the run."""
    def script(call):
        calls.append(call)
        if "# Skill: terraform-authoring" in call.system:
            return T.bundle(tf)
        raise AssertionError(f"no other agent may be called: {call.system[:80]}")
    return script


async def mono_setup(tmp_path, tools, script, *, env=None, health=200):
    """A merged AIMosaic-like repository: packaging files where modular-monorepo puts them, architecture with that layout."""
    arch, _ = await A.designed()
    arch["layout"] = L.load_profile("modular-monorepo")
    store = RunStore.create(tmp_path / "runs", "run-1", work_type="new_development", topic_branch="feature/initial-setup")
    store.write_artifact("architecture_approved", arch)
    ws = Workspace(tmp_path / "mosaic", tmp_path / "wt", "feature/initial-setup", GitRules.load())
    ws.init_new("Mosaic")
    pk = L.packaging(MONO)
    for path, text in ((pk["dockerfile"], DOCKERFILE), (pk["compose"], COMPOSE), (pk["env_example"], ENV_EXAMPLE)):
        (ws.repo / path).parent.mkdir(parents=True, exist_ok=True)
        (ws.repo / path).write_text(text, encoding="utf-8")
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "feat: app")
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


def terraform_dirs(tools) -> set[str]:
    return {Path(cwd).as_posix() for exe, sub, cwd in tools.commands if exe == "terraform" and sub != "version"}


def decisions(store) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((store.path / "approvals").glob("*decision*.json"))]


# ---- helpers and checks ---------------------------------------------------------------------------


def test_release_settings_come_from_the_layout():
    assert infra_dir(None) == infra_dir(WEB) == "infra/"
    assert infra_dir(MONO) == TF_DIR
    assert infra_dir({**WEB, "release": {"infra_dir": "./"}}) == "infra/"  # never the repository root
    assert workflows_allowed(None) and workflows_allowed(WEB) and not workflows_allowed(MONO)
    assert offered_scopes(WEB) == SCOPES and offered_scopes(MONO) == ("infra", "skip")
    assert not in_scope("both", "S18", workflows=False) and in_scope("both", "S18") and in_scope("infra", "S17", workflows=False)
    assert repo_root_from("infra/") == ".." and repo_root_from(TF_DIR) == "../../../.."


def test_terraform_checks_scope_the_layout_folder():
    assert not failures(check_terraform(T.bundle(MONO_TF), T.DEPLOY, layout=MONO))
    outside = failures(check_terraform(T.bundle(T.GOOD_TF), T.DEPLOY, layout=MONO))
    assert outside and all(f.startswith("T01") for f in outside)
    assert any("infra/main.tf is outside the file scope ['infra/terraform/envs/local/**']" in f for f in outside)
    assert not failures(check_terraform(T.bundle(T.GOOD_TF), T.DEPLOY))  # python-web-v1, unchanged
    assert not failures(check_terraform(T.bundle(T.GOOD_TF), T.DEPLOY, layout=WEB))


def test_workflow_checks_refuse_every_bundle_when_the_layout_forbids_workflows():
    refused = failures(check_workflows(T.bundle([(T.CI, T.GOOD_CI)]), layout=MONO))
    assert len(refused) == 1 and refused[0].startswith("C01") and "modular-monorepo does not allow CI/CD workflows" in refused[0]
    assert all(r.ok for r in check_workflows(T.bundle([(T.CI, T.GOOD_CI)]), layout=WEB))


# ---- modular-monorepo release runs ----------------------------------------------------------------


async def test_monorepo_offers_only_infra_and_writes_terraform_in_the_layout_folder(tmp_path):
    tools, calls = T.FakeTools(), []
    store, ws, release = await mono_setup(tmp_path, tools, infra_only(MONO_TF, calls), env=T.FULL_ENV)
    reviewer = ScriptedGates({"G-DELIVERY": [T.approve(scope="both"), T.approve(scope="cicd"), T.approve(scope="infra")]})
    result = await run_release_phase(release, reviewer, store)
    assert result.status == "completed", result.reason

    # G-DELIVERY offers infra and skip only; both and cicd are refused with the reason; G-CICD is never asked
    asked = [r.gate for r in reviewer.requests]
    assert asked == ["G-DELIVERY", "G-DELIVERY", "G-DELIVERY", "G-INFRA", "G-APPLY"]
    first = reviewer.requests[0]
    assert first.data["scopes"] == ("infra", "skip") and first.data["workflows"] is False and first.data["infra_dir"] == TF_DIR
    assert "Choose scope: infra · skip (decision.data.scope). CI/CD is not offered: the repository layout modular-monorepo" in first.summary
    assert "CI/CD is not offered" in first.summary.split("\nChoose scope:")[0]  # S16's own summary says so too
    assert "Still missing: a valid scope (both needs CI/CD; CI/CD is not offered" in reviewer.requests[1].summary
    assert "Still missing: a valid scope (cicd needs CI/CD; CI/CD is not offered" in reviewer.requests[2].summary
    assert "choose infra or skip" in reviewer.requests[2].summary
    assert store.read_artifact("delivery_scope")["scope"] == "infra"
    assert any(d["gate"] == "G-CICD" and d["reviewer"] == "platform" and "CI/CD is not offered" in d["comment"] for d in decisions(store))
    context = store.read_artifact("release_context")
    assert context["workflows"] is False and context["scopes"] == ["infra", "skip"] and context["infra_dir"] == TF_DIR
    assert context["packaging"]["dockerfile"] == "infra/docker/api.Dockerfile"

    # the agent was told the layout's folder and shown the layout's packaging files
    assert len(calls) == 1 and "github-actions" not in calls[0].system
    ctx = context_of(calls[0].user)
    assert ctx["file_scope"] == [TF_DIR + "**"]
    assert ctx["layout"] == {"name": "modular-monorepo", "infra_dir": TF_DIR, "repo_root_from_infra_dir": "../../../..",
                             "dockerfile": "infra/docker/api.Dockerfile", "compose": "infra/local/compose.yaml",
                             "env_example": "config/env/api/.env.example"}
    shown = [ctx[k] for k in ("dockerfile", "compose_yaml", "env_example")]  # git show output, trailing newline stripped
    assert shown == [text.strip() for text in (DOCKERFILE, COMPOSE, ENV_EXAMPLE)]

    # Terraform lives in infra/terraform/envs/local/ only, with its .gitignore; nothing under .github/, no cicd branch
    on_dev = set(ws.git("ls-tree", "-r", "--name-only", "development").splitlines())
    infra_files = set(ws.git("ls-tree", "-r", "--name-only", "infra/initial-setup").splitlines())
    added = infra_files - on_dev
    assert {TF_DIR + "main.tf", TF_DIR + "versions.tf", TF_DIR + ".gitignore", TF_DIR + ".terraform.lock.hcl"} <= added
    assert all(p.startswith(TF_DIR) for p in added), added
    assert "infra/main.tf" not in infra_files and "infra/.gitignore" not in infra_files
    assert not any(p.endswith(("tfplan", ".tfstate", ".auto.tfvars.json")) or "/.terraform/" in p for p in infra_files)
    assert "cicd/initial-setup" not in ws.branches()
    for branch in ws.branches():
        assert not any(p.startswith(".github/") for p in ws.git("ls-tree", "-r", "--name-only", branch).splitlines()), branch
    assert store.read_artifact("infra")["infra_dir"] == TF_DIR
    assert f"Terraform Docker provider in `{TF_DIR}`" in (store.path / "docs" / "infra.md").read_text(encoding="utf-8")
    assert not (store.path / "docs" / "pipelines.md").exists()

    # every terraform command ran in the layout's folder (plan, then apply of the approved commit)
    dirs = terraform_dirs(tools)
    assert dirs and all(d.endswith(TF_DIR.rstrip("/")) for d in dirs), dirs
    assert tools.ran("plan") and tools.ran("apply") and tools.tfvars_seen[-1][0] == "apply"
    assert not list(tmp_path.rglob("platform.auto.tfvars.json"))
    assert store.read_artifact("infra_apply")["ok"]


async def test_monorepo_failed_smoke_test_destroys_from_the_layout_folder(tmp_path):
    tools = T.FakeTools()
    store, _ws, release = await mono_setup(tmp_path, tools, infra_only(MONO_TF, []), env=T.FULL_ENV, health=503)
    result = await run_release_phase(release, ScriptedGates({"G-DELIVERY": [T.approve(scope="infra")]}), store)
    assert result.status == "failed" and "removed the new resources" in result.reason
    destroy_dirs = {Path(cwd).as_posix() for exe, sub, cwd in tools.commands if exe == "terraform" and sub == "destroy"}
    assert destroy_dirs and all(d.endswith(TF_DIR.rstrip("/")) for d in destroy_dirs)


async def test_monorepo_failed_apply_rolls_back_to_the_last_applied_commit(tmp_path):
    tools = T.FakeTools(apply_ok=(False, True))
    store, ws, release = await mono_setup(tmp_path, tools, infra_only(MONO_TF, []), env=T.FULL_ENV)
    old = ws.branch_worktree("infra/previous", "development")
    previous = ws.commit_files(old, [{"path": p, "content": c} for p, c in MONO_TF], "build(infra): previous", "run-0")
    ws.remove_worktree(old)
    release.last_applied_file.parent.mkdir(parents=True, exist_ok=True)
    release.last_applied_file.write_text(json.dumps({"commit": previous, "branch": "infra/initial-setup", "url": ""}), encoding="utf-8")
    result = await run_release_phase(release, ScriptedGates({"G-DELIVERY": [T.approve(scope="infra")]}), store)
    assert result.status == "failed" and f"rolled back to {previous[:8]}" in result.reason
    assert len(tools.ran("apply")) == 2 and not tools.ran("destroy")
    assert all(d.endswith(TF_DIR.rstrip("/")) for d in terraform_dirs(tools))


async def test_monorepo_skip_builds_nothing(tmp_path):
    tools = T.FakeTools()
    store, ws, release = await mono_setup(tmp_path, tools, infra_only(MONO_TF, []))
    reviewer = ScriptedGates({"G-DELIVERY": [T.approve(scope="skip")]})
    result = await run_release_phase(release, reviewer, store)
    assert result.status == "completed", result.reason
    assert [r.gate for r in reviewer.requests] == ["G-DELIVERY"] and not tools.commands
    assert "infra/initial-setup" not in ws.branches() and "cicd/initial-setup" not in ws.branches()


async def test_monorepo_cicd_never_runs_even_when_the_scope_says_both(tmp_path):
    """Defence in depth: a scope written by hand (or an older run) cannot reach W6 when the layout forbids workflows."""
    store, ws, release = await mono_setup(tmp_path, T.FakeTools(), infra_only(MONO_TF, []))
    store.write_artifact("delivery_scope", {"scope": "both", "target": "local", "by": "lead", "target_defaulted": True})
    outcome = await release.cicd(None)  # returns before the task context is used
    assert "CI/CD is not offered" in outcome.summary and "cicd/initial-setup" not in ws.branches()
    inner = ScriptedGates()
    decision = await ReleaseGates(inner, store).request(GateRequest("G-CICD", "S18", 1, "pipelines"))
    assert decision.reviewer == "platform" and "CI/CD is not offered" in decision.comment and not inner.requests
    release.on_stage_approved("S18", None)  # nothing to publish
    assert not (store.path / "docs" / "pipelines.md").exists()


# ---- python-web-v1: unchanged ---------------------------------------------------------------------


async def test_python_web_v1_keeps_infra_and_github_workflows(tmp_path):
    tools, seen = T.FakeTools(), []
    store, ws, release = await T.release_setup(tmp_path, tools, T.agent_script(seen=seen), env=T.FULL_ENV)
    reviewer = ScriptedGates({"G-DELIVERY": [T.approve(scope="both")]})
    result = await run_release_phase(release, reviewer, store)
    assert result.status == "completed", result.reason
    first = reviewer.requests[0]
    assert first.data["scopes"] == SCOPES and first.data["workflows"] is True and first.data["infra_dir"] == "infra/"
    assert "\nChoose scope: both · infra · cicd · skip (decision.data.scope).\nChoose target:" in first.summary
    infra_ctx = next(context_of(u) for u in seen if '"infra_dir"' in u)
    assert infra_ctx["file_scope"] == ["infra/**"] and infra_ctx["dockerfile"] == "FROM python:3.13-slim"
    assert infra_ctx["layout"]["repo_root_from_infra_dir"] == ".." and infra_ctx["layout"]["dockerfile"] == "Dockerfile"
    assert infra_ctx["layout"]["compose"] == "compose.yaml" and infra_ctx["layout"]["env_example"] == ".env.example"
    ci_ctx = next(context_of(u) for u in seen if '"workflows_dir"' in u)
    assert ci_ctx["file_scope"] == [".github/workflows/**"] and ci_ctx["layout"]["requirements"] == "requirements.txt"
    assert ci_ctx["layout"]["coverage"] == ["backend"] and ci_ctx["layout"]["dockerfile"] == "Dockerfile"
    assert {"infra/main.tf", "infra/.gitignore"} <= set(ws.git("ls-tree", "-r", "--name-only", "infra/initial-setup").splitlines())
    assert ".github/workflows/ci.yml" in ws.git("ls-tree", "-r", "--name-only", "cicd/initial-setup").splitlines()
    assert all(Path(d).name == "infra" for d in terraform_dirs(tools))


# ---- skills ---------------------------------------------------------------------------------------


def test_release_skills_name_no_fixed_folders_and_pins_match():
    catalog = SkillCatalog()
    for agent, name in (("w5-infra", "terraform-authoring"), ("w6-cicd", "github-actions-authoring"),
                        ("a18-architect", "deployment-architecture")):
        _, skill = catalog.resolve(agent, name)  # the agent's pin equals the catalog version
        assert "task_context.layout" in skill.instructions, name
    tf = catalog.skill("terraform-authoring").instructions
    ci = catalog.skill("github-actions-authoring").instructions
    assert "under `infra/`" not in tf and "layout.infra_dir" in tf and "layout.repo_root_from_infra_dir" in tf
    assert "bandit -r backend" not in ci and "layout.coverage" in ci and "layout.dockerfile" in ci


def test_generator_holds_the_same_skill_texts():
    spec = importlib.util.spec_from_file_location("gen_release_agents", ROOT / "scripts" / "gen_release_agents.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    for name, (version, _scope, text) in gen.SKILLS.items():
        assert (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8") == f"# Skill: {name}\n\n{text}\n"
        assert f"version: {version}\n" in (ROOT / "skills" / name / "skill.yaml").read_text(encoding="utf-8")
    for agent_id, (_title, _body, skills) in gen.AGENTS.items():
        pins = (ROOT / "agents" / agent_id / "skills.yaml").read_text(encoding="utf-8")
        assert all(f"{{name: {s}, version: {gen.SKILLS[s][0]}}}" in pins for s in skills)
