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
    apps = {o["key"] for g in groups if g["key"] == "app_type" for o in g["options"] if not o.get("synthetic")}
    assert {"web", "enterprise", "desktop", "mobile", "api_service"} <= apps and groups[0]["key"] == "app_type"
    assert {"app_type", "domain", "compliance", "frontend", "styling", "backend", "api", "database", "cache", "auth", "integrations", "testing",
            "runtime"} <= keys
    domains = {o["key"] for g in groups if g["key"] == "domain" for o in g["options"]}
    assert {"general", "banking", "insurance", "retail", "healthcare", "education", "logistics", "saas_b2b", "ai_aggregator"} <= domains
    assert len(domains) >= 30
    regs = {o["key"] for g in groups if g["key"] == "compliance" for o in g["options"]}
    assert {"gdpr", "dpdp", "hipaa", "pci", "soc2", "kyc_aml", "eu_ai_act"} <= regs
    for g in groups:
        assert g["type"] in ("radio", "checkbox")
        opts = {o["key"] for o in g["options"]}
        assert (g["default"] in opts) if g["type"] == "radio" else set(g["default"]) <= opts
        assert (g["options"][0]["key"] == "auto") != bool(g.get("no_auto")), g["key"]  # Auto first, unless the group says no_auto
        assert g["options"][-1]["key"] == "other" and g["options"][-1]["needs_text"]
        assert set((g.get("when") or {}).get("app_type") or []) <= apps, g["key"]
        assert set(g["other_skills"]) <= skills and g["other_support"] in ("full", "experimental"), g["key"]
        for o in g["options"]:
            if o.get("synthetic"):
                continue
            assert o["label"] and o["stack"] and o.get("support") in ("full", "experimental"), (g["key"], o["key"])
            assert set(o.get("skill_notes") or {}) <= skills, (g["key"], o["key"])
            assert set((o.get("when") or {}).get("app_type") or []) <= apps, (g["key"], o["key"])
            assert not o.get("sql_layer") or o["sql_layer"] in o["stack"], (g["key"], o["key"])  # the phrase dropped for non-SQL storage
    labels = {o["key"] for g in groups if g["key"] == "frontend" for o in g["options"]}
    assert {"vanilla", "react", "angular", "vue", "svelte", "nextjs", "htmx"} <= labels


def test_choices_set_the_stack_and_add_notes_to_the_affected_skills(tmp_path, catalog):
    store = store_at(tmp_path)
    out = O.apply_choices(store, {"frontend": "react", "database": "sqlite", "backend": "express", "integrations": ["stripe", "twilio"]}, "lead")
    stack = O.current_stack(store)
    assert stack["frontend"].startswith("React 18") and stack["database"].startswith("SQLite") and stack["name"].startswith("custom-web-react")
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


def test_domain_and_compliance_reach_the_urs_and_requirements_writers(tmp_path, catalog):
    store = store_at(tmp_path)
    out = O.apply_choices(store, {"domain": "healthcare", "compliance": ["hipaa", "gdpr"]}, "lead")
    stack = O.current_stack(store)
    assert stack["domain"].startswith("healthcare") and stack["compliance"] == ["GDPR / UK GDPR", "HIPAA"]  # file order
    assert "Business domain: Healthcare (providers, clinics, telehealth)" in out["picked"]
    nfr, edited = O.skill_text(store, "nfr-elicitation")
    assert edited and "protected health information" in nfr and "HIPAA: PHI safeguards" in nfr and "GDPR: lawful basis" in nfr
    token = use_overlay(store.path / "overrides")
    try:  # the URS author (S2) and the analyst (S3) get the notes, not only the later stages
        assert "Healthcare: actors are patient" in SkillCatalog(catalog).system_prompt("a01-urs-author", "urs-scope")
        assert "clinical records are never deleted" in SkillCatalog(catalog).system_prompt("a03-requirements", "requirements-analysis")
    finally:
        reset_overlay(token)
    listed = {s["name"]: s for s in O.listing(store)["skills"]}
    assert "S2 URS" in listed["urs-scope"]["stages"] and listed["urs-scope"]["edited"]
    md = O.review_markdown(store)
    assert "| domain | healthcare" in md and "| compliance | GDPR / UK GDPR, HIPAA |" in md and "shaped the URS and requirements" in md
    O.apply_choices(store, {"domain": "ai_aggregator"}, "lead")
    assert "routed to a model by policy" in O.skill_text(store, "requirements-analysis")[0]
    assert "protected health information" not in O.skill_text(store, "nfr-elicitation")[0]  # the old domain's notes are gone


def test_choices_saved_before_a_new_group_get_its_default(tmp_path, catalog):
    store = store_at(tmp_path)
    (store.path / "overrides").mkdir(parents=True)
    (store.path / "overrides" / "choices.json").write_text(json.dumps({"frontend": "react"}), encoding="utf-8")
    choices = O.current_choices(store)
    assert choices["frontend"] == "react" and choices["domain"] == "general" and choices["compliance"] == []


def test_auto_and_other_in_every_group(tmp_path, catalog):
    store = store_at(tmp_path)
    out = O.apply_choices(store, {"domain": "auto", "compliance": ["auto", "gdpr"], "frontend": "auto", "database": "other",
                                  "auth": "other", "other": {"database": "  Oracle 23ai  ", "auth": "Okta SAML"}}, "lead")
    stack = O.current_stack(store)
    assert stack["domain"] == "business domain decided by the agents from the need"
    assert stack["compliance"][0].startswith("regulations identified by the agents") and "GDPR / UK GDPR" in stack["compliance"]
    assert stack["frontend"].startswith("HTML, CSS and vanilla")  # technical Auto = the recommended option, one for everyone
    assert stack["database"] == "Oracle 23ai" and stack["auth"] == "Okta SAML"
    assert "Database: Other: Oracle 23ai" in out["experimental"] and "Sign-in: Other: Okta SAML" in out["experimental"]
    assert "Identify the industry from the need" in O.skill_text(store, "urs-scope")[0]
    assert "Identify which regulations apply" in O.skill_text(store, "nfr-elicitation")[0]
    assert "Use Oracle 23ai" in O.skill_text(store, "sqlalchemy-models")[0]
    assert "record it as a decision" in O.skill_text(store, "solution-architecture")[0]
    assert O.current_choices(store)["other"] == {"database": "Oracle 23ai", "auth": "Okta SAML"}
    with pytest.raises(ValueError, match="describe the 'Other' choice"):
        O.apply_choices(store, {"database": "other"}, "lead")
    with pytest.raises(ValueError, match="under 300"):
        O.apply_choices(store, {"database": "other", "other": {"database": "x" * 301}}, "lead")
    labels = {g["key"]: g["options"][0]["label"] for g in O.options()["groups"]}
    assert labels["domain"] == "Auto: let the agents decide" and labels["frontend"].startswith("Auto: recommended (HTML")


def test_local_file_storage_options(tmp_path, catalog):
    store = store_at(tmp_path)
    labels = {o["key"]: o["label"] for g in O.options()["groups"] if g["key"] == "database" for o in g["options"]}
    assert {"sqlite", "files_csv", "files_json", "files_binary"} <= set(labels) and "default" in labels["sqlite"]
    O.apply_choices(store, {"database": "files_binary"}, "lead")
    assert O.current_stack(store)["database"].startswith("local binary files in MessagePack")
    repo = O.skill_text(store, "sqlalchemy-models")[0]
    assert "msgpack" in repo and "never pickle" in repo and "temporary file and rename" in repo
    O.apply_choices(store, {"database": "files_csv"}, "lead")
    assert "DictReader" in O.skill_text(store, "sqlalchemy-models")[0] and "msgpack" not in O.skill_text(store, "sqlalchemy-models")[0]


def test_low_end_machine_runtimes(tmp_path, catalog):
    store = store_at(tmp_path)
    keys = {o["key"]: o for g in O.options()["groups"] if g["key"] == "runtime" for o in g["options"]}
    assert keys["compose_light"]["support"] == "full" and keys["native_light"]["support"] == "experimental"
    out = O.apply_choices(store, {"runtime": "compose_light", "database": "sqlite"}, "lead")
    assert "mem_limit 512m" in O.skill_text(store, "dockerize")[0] and not out["experimental"]
    out = O.apply_choices(store, {"runtime": "native_light", "database": "files_json"}, "lead")
    assert "run.ps1" in O.skill_text(store, "dockerize")[0] and out["experimental"] == ["Runtime: No Docker: run directly with Python (very low-end machine)"]


def test_application_type_decides_which_groups_apply(tmp_path, catalog):
    store = store_at(tmp_path)
    groups = O.options()["groups"]
    shown = {app: [g["key"] for g in groups if O.visible(g, app)] for app in ("web", "enterprise", "desktop", "mobile", "api_service")}
    assert "frontend" in shown["web"] and "desktop_ui" not in shown["web"] and "enterprise" not in shown["web"]
    assert {"frontend", "enterprise", "runtime"} <= set(shown["enterprise"])
    assert {"desktop_ui", "desktop_packaging"} <= set(shown["desktop"]) and not {"frontend", "styling", "runtime", "cache"} & set(shown["desktop"])
    assert "mobile_ui" in shown["mobile"] and "frontend" not in shown["mobile"] and "runtime" in shown["mobile"]
    assert "frontend" not in shown["api_service"] and "backend" in shown["api_service"]
    assert all({"domain", "compliance", "backend", "database", "auth", "testing"} <= set(keys) for keys in shown.values())
    backend = next(g for g in groups if g["key"] == "backend")
    assert "embedded" in [o["key"] for o in O.offered(backend, "desktop")] and "embedded" not in [o["key"] for o in O.offered(backend, "web")]

    out = O.apply_choices(store, {"app_type": "desktop", "desktop_ui": "qt", "backend": "embedded", "database": "files_json",
                                  "frontend": "react", "runtime": "kubernetes"}, "lead")  # web-only picks are ignored for a desktop app
    stack = O.current_stack(store)
    assert stack["app_type"].startswith("desktop application") and stack["desktop_ui"].startswith("Python desktop app with Qt")
    assert stack["desktop_packaging"].startswith("MSIX") and stack["backend"].startswith("no server")
    assert "frontend" not in stack and "runtime" not in stack and "cache" not in stack  # removed from the base stack too
    assert stack["name"].startswith("custom-desktop-qt-msix")
    assert "frontend" not in out["choices"] and "runtime" not in out["choices"]
    assert "PySide6" in O.skill_text(store, "frontend-ui")[0] and "instead of a container image" in O.skill_text(store, "dockerize")[0]
    assert "Application type: Desktop application (Windows / macOS / Linux)" in out["experimental"]
    assert "| desktop_ui |" in O.review_markdown(store) and "| frontend |" not in O.review_markdown(store)

    out = O.apply_choices(store, {"app_type": "enterprise", "enterprise": ["sso", "multitenant"]}, "lead")
    stack = O.current_stack(store)
    assert stack["frontend"].startswith("HTML, CSS and vanilla") and "desktop_ui" not in stack
    assert stack["enterprise"][0].startswith("single sign-on") and "tenant id" in O.skill_text(store, "data-modeling")[0]
    assert "PySide6" not in O.skill_text(store, "frontend-ui")[0]  # notes from the desktop choice are gone

    with pytest.raises(ValueError, match="offered for this application type"):
        O.apply_choices(store, {"app_type": "web", "backend": "embedded"}, "lead")
    assert not any(o["key"] == "auto" for o in groups[0]["options"])  # the application type is always the reviewer's choice
    O.apply_choices(store, {"app_type": "other", "other": {"app_type": "browser extension"}}, "lead")
    assert O.current_stack(store)["app_type"] == "browser extension" and "frontend" in O.current_stack(store)  # Other: web groups


def test_langflow_run_settings_follow_the_application_type():
    pytest.importorskip("lfx")
    from platform_components.agentic_platform.run_settings import AgenticRunSettingsComponent, _choice_inputs

    comp = AgenticRunSettingsComponent()
    cfg = {i.name: {"show": i.show, "options": getattr(i, "options", None), "value": i.value} for i in _choice_inputs()}
    assert cfg["stack_frontend"]["show"] and not cfg["stack_desktop_ui"]["show"] and not cfg["stack_enterprise"]["show"]
    assert not any(o.startswith("No server") for o in cfg["stack_backend"]["options"])  # desktop-only option hidden for web
    assert not any(o.startswith("Auto") for o in cfg["stack_app_type"]["options"])
    desktop = next(o for o in cfg["stack_app_type"]["options"] if o.startswith("Desktop"))
    cfg["stack_runtime"]["value"] = next(o for o in cfg["stack_runtime"]["options"] if o.startswith("Kubernetes"))
    out = comp.update_build_config(cfg, desktop, "stack_app_type")
    assert out["stack_desktop_ui"]["show"] and out["stack_desktop_packaging"]["show"]
    assert not out["stack_frontend"]["show"] and not out["stack_runtime"]["show"] and not out["stack_cache"]["show"]
    embedded = next(o for o in out["stack_backend"]["options"] if o.startswith("No server"))
    for name, field in out.items():
        setattr(comp, name, field["value"])
    comp.stack_app_type, comp.stack_backend = desktop, embedded
    chosen = comp._choices()
    assert chosen["app_type"] == "desktop" and chosen["backend"] == "embedded" and chosen["desktop_ui"] == "electron"
    assert "frontend" not in chosen and "runtime" not in chosen
    web = next(o for o in cfg["stack_app_type"]["options"] if o.startswith("Web"))
    out = comp.update_build_config(out, web, "stack_app_type")  # back to web: the desktop-only backend goes back to the default
    assert out["stack_backend"]["value"].startswith("FastAPI") and out["stack_frontend"]["show"] and not out["stack_desktop_ui"]["show"]


def test_non_sql_storage_drops_the_orm_from_the_backend_line(tmp_path, catalog):
    store = store_at(tmp_path)
    O.apply_choices(store, {"database": "files_json"}, "lead")
    backend = O.current_stack(store)["backend"]
    assert "SQLAlchemy" not in backend and "Alembic" not in backend and backend.startswith("FastAPI 0.1xx on Python 3.13, pytest")
    assert "no SQL ORM or migrations" in backend
    O.apply_choices(store, {"database": "postgresql"}, "lead")
    assert "SQLAlchemy 2, Alembic migrations" in O.current_stack(store)["backend"]  # SQL storage keeps it
    O.apply_choices(store, {"backend": "spring", "database": "mongodb"}, "lead")
    assert O.current_stack(store)["backend"].startswith("Java 21 with Spring Boot 3, JUnit 5; no SQL ORM")
    O.apply_choices(store, {"backend": "auto", "database": "files_csv"}, "lead")  # Auto = FastAPI, the same rule
    assert "SQLAlchemy" not in O.current_stack(store)["backend"]
    groups = {g["key"]: g for g in O.options()["groups"]}
    no_sql = {o["key"] for o in groups["database"]["options"] if o.get("no_sql")}
    assert no_sql == {"files_csv", "files_json", "files_binary", "mongodb"}
    assert all(o.get("sql_layer") for o in groups["backend"]["options"] if not o.get("synthetic") and o["key"] != "embedded")
