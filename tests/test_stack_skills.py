"""Stack & skills review (S3b, G-STACK): radio / checkbox stack choices, per-run skill edits, catalog edits, the Inbox editor."""

import json
import shutil
import threading
import urllib.error
import urllib.request

import pytest
import yaml

from governance.code_checks import check_routes, check_ui_calls
from platform_core import overrides as O
from platform_core.inbox.server import serve
from platform_core.runstore import RunStore
from platform_core.skills import SkillCatalog, reset_overlay, use_overlay
from platform_core.stages.architecture import load_stack


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    """A private copy of skills/, agents/ and patterns/ so catalog edits never touch the repo."""
    root = tmp_path / "repo"
    for part in ("skills", "agents", "patterns", "contracts"):
        shutil.copytree(O.ROOT / part, root / part)
    monkeypatch.setattr(O, "ROOT", root)
    monkeypatch.setattr(O, "STACK_FILE", root / "patterns" / "stack.yaml")
    monkeypatch.setattr(O, "OPTIONS_FILE", root / "patterns" / "stack_options.yaml")
    return root


def store_at(tmp_path, run_id="run-stack"):
    return RunStore.create(tmp_path / "runs", run_id, need="To-do app", work_type="new_development", topic_branch="feature/initial-setup")


def test_every_option_is_complete_and_names_real_skills():
    groups = O.options()["groups"]
    skills = {p.name for p in (O.ROOT / "skills").iterdir() if (p / "SKILL.md").exists()}
    keys = {g["key"] for g in groups}
    assert {"frontend", "styling", "backend", "api", "database", "cache", "auth", "integrations", "testing", "runtime"} <= keys
    for g in groups:
        assert g["type"] in ("radio", "checkbox")
        opts = {o["key"] for o in g["options"]}
        assert (g["default"] in opts) if g["type"] == "radio" else set(g["default"]) <= opts
        for o in g["options"]:
            assert o["label"] and o["stack"] and o.get("support") in ("full", "experimental"), (g["key"], o["key"])
            assert set(o.get("skill_notes") or {}) <= skills, (g["key"], o["key"])
    labels = {o["key"] for g in groups if g["key"] == "frontend" for o in g["options"]}
    assert {"vanilla", "react", "angular", "vue", "svelte", "nextjs", "htmx"} <= labels


def test_choices_set_the_stack_and_add_notes_to_the_affected_skills(tmp_path, catalog):
    store = store_at(tmp_path)
    out = O.apply_choices(store, {"frontend": "react", "database": "sqlite", "backend": "express", "integrations": ["stripe", "twilio"]}, "lead")
    stack = O.current_stack(store)
    assert stack["frontend"].startswith("React 18") and stack["database"].startswith("SQLite") and stack["name"].startswith("custom-react")
    assert stack["integrations"] == ["payments through Stripe Checkout with signed webhooks", "SMS and WhatsApp messages through Twilio"]
    assert stack["module_roots"]["frontend"] == "frontend/"  # kept from the base stack
    ui, edited = O.skill_text(store, "frontend-ui")
    assert edited and O.NOTES_HEADER in ui and "React 18 function components" in ui
    docker, _ = O.skill_text(store, "dockerize")
    assert "Node 20" in docker and "SQLite" in docker  # notes from two groups merged into one skill
    assert out["experimental"] == ["Backend: Node.js 20 + Express (TypeScript)"] and O.experimental_choices(store) == out["experimental"]
    O.apply_choices(store, {"frontend": "vanilla"}, "lead")  # back to defaults: the notes go, the catalog text comes back
    assert not O.skill_text(store, "frontend-ui")[1] and not O.skill_text(store, "dockerize")[1]
    with pytest.raises(ValueError, match="not one of"):
        O.apply_choices(store, {"frontend": "cobol"}, "lead")
    assert [e["kind"] for e in O.edits(store)] == ["choices", "choices"]


def test_run_edits_are_used_by_the_agents_only_in_that_run(tmp_path, catalog):
    store = store_at(tmp_path)
    O.save_skill(store, "frontend-ui", "# Skill: frontend-ui\n\nUse Web Components.", "lead")
    cat = SkillCatalog(catalog)
    assert "Use Web Components" not in cat.system_prompt("a07-ui", "frontend-ui")  # no overlay active: catalog text
    token = use_overlay(store.path / "overrides")
    try:
        skill = SkillCatalog(catalog).skill("frontend-ui")
        assert skill.edited and "Use Web Components" in SkillCatalog(catalog).system_prompt("a07-ui", "frontend-ui")
    finally:
        reset_overlay(token)
    assert O.revert_skill(store, "frontend-ui", "lead") and not O.skill_text(store, "frontend-ui")[1]
    with pytest.raises(ValueError, match="unknown skill"):
        O.save_skill(store, "../etc", "x", "lead")
    with pytest.raises(ValueError, match="reviewer"):
        O.save_skill(store, "frontend-ui", "x", " ")


def test_saving_to_the_catalog_bumps_the_version_and_every_pin(tmp_path, catalog):
    store = store_at(tmp_path)
    before = yaml.safe_load((catalog / "skills" / "api-client" / "skill.yaml").read_text(encoding="utf-8"))["version"]
    out = O.save_skill(store, "api-client", "# Skill: api-client\n\nOne module per API area.", "lead", scope="catalog")
    major, minor, patch = before.split(".")
    assert out["version"] == f"{major}.{minor}.{int(patch) + 1}" and "a07-ui" in out["agents_updated"]
    assert "One module per API area." in (catalog / "skills" / "api-client" / "SKILL.md").read_text(encoding="utf-8")
    assert f"{{name: api-client, version: {out['version']}}}" in (catalog / "agents" / "a07-ui" / "skills.yaml").read_text(encoding="utf-8")
    SkillCatalog(catalog).resolve("a07-ui", "api-client")  # pins and catalog agree


def test_stack_overlay_reaches_the_architect_and_g_stack_freezes_it(tmp_path, catalog):
    import asyncio

    from platform_core.gates import GateDecision
    from platform_core.scheduler import TaskContext, TaskSpec

    store = store_at(tmp_path)
    O.apply_choices(store, {"frontend": "angular", "auth": "oidc"}, "lead")
    token = use_overlay(store.path / "overrides")
    try:
        assert load_stack()["frontend"].startswith("Angular 17")
    finally:
        reset_overlay(token)
    assert load_stack()["frontend"].startswith("HTML")  # without the overlay: the approved default
    outcome = asyncio.run(O.stack_executor(store)(TaskContext("r", TaskSpec("stack", "S3b", "platform"), 1, None)))
    assert "UI Angular 17" in outcome.summary and outcome.artifacts["stack_and_skills"]["skills"]
    O.save_skill(store, "frontend-ui", "# Skill: frontend-ui\n\nEdited after the request.", "lead")
    O.finalize_on_approval(store)("S3b", GateDecision("approve", "lead"))
    frozen = store.read_artifact("stack_and_skills_approved")
    assert frozen["approved_by"] == "lead" and any(s["name"] == "frontend-ui" and s["edited"] for s in frozen["skills"])
    md = (store.path / "docs" / "stack-and-skills.md").read_text(encoding="utf-8")
    assert "Angular 17" in md and "frontend-ui@" in md and "✎" in md and "/skills?run=run-stack" in md


def test_checks_cover_every_offered_stack():
    endpoints = [{"id": "EP-1", "method": "GET", "path": "/api/tasks", "component_id": "C1"}]
    ts_backend = {"files": [{"path": "backend/app/tasks/router.ts", "content": "router.get('/api/tasks', list)", "purpose": ""}]}
    assert check_routes(ts_backend, endpoints).ok
    tsx_ui = {"files": [{"path": "frontend/tasks/App.tsx", "content": "fetch('/api/unknown')", "purpose": ""}]}
    assert not check_ui_calls(tsx_ui, endpoints).ok  # .tsx is checked now (it used to be skipped)


async def test_inbox_stack_and_skills_editor(tmp_path, catalog):
    import asyncio

    store_at(tmp_path, "run-ui")
    server = serve(tmp_path / "runs", port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    try:
        status, page = await asyncio.to_thread(call, "/skills?run=run-ui")
        assert status == 200 and "Stack and skills" in page and 'type: g.type === "radio" ? "radio" : "checkbox"' in page
        status, body = await asyncio.to_thread(call, "/api/skills?run=run-ui")
        data = json.loads(body)
        assert status == 200 and data["choices"]["frontend"] == "vanilla" and any(s["name"] == "frontend-ui" for s in data["skills"])
        assert (await asyncio.to_thread(call, "/api/skills?run=nope"))[0] == 404
        assert (await asyncio.to_thread(call, "/api/skills/choices", {"run": "run-ui", "choices": {"frontend": "vue"}}))[0] == 400  # no reviewer
        status, body = await asyncio.to_thread(call, "/api/skills/choices", {"run": "run-ui", "reviewer": "lead", "choices": {"frontend": "vue"}})
        assert status == 200 and "frontend-ui" in json.loads(body)["skills_changed"]
        status, _ = await asyncio.to_thread(call, "/api/skills/save", {"run": "run-ui", "reviewer": "lead", "name": "ux-spec", "text": "# Skill: ux-spec\n\nMobile first."})
        assert status == 200
        data = json.loads((await asyncio.to_thread(call, "/api/skills?run=run-ui"))[1])
        assert data["choices"]["frontend"] == "vue" and next(s for s in data["skills"] if s["name"] == "ux-spec")["edited"]
        assert [e["kind"] for e in data["edits"]] == ["choices", "skill"]
        assert json.loads((await asyncio.to_thread(call, "/api/skills/revert", {"run": "run-ui", "reviewer": "lead", "name": "ux-spec"}))[1])["reverted"]
    finally:
        server.shutdown()
