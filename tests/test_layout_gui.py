"""Repository layout profiles in the GUI: the Run Settings choice (saved with the run, Auto detection), the output map, the
documents published into the app repository, and the layout shown at G-STACK (Stack & skills)."""

import asyncio

import pytest
import yaml

from governance import layout as L
from platform_core import gui_pipeline as N
from platform_core import layout as PL
from platform_core import overrides as O
from platform_core.runstore import RunStore

MODULAR = "modular-monorepo"


def make_store(tmp_path, run_id="run-l", repo=None, work_type="new_development"):
    runs = tmp_path / "runs"
    store = RunStore.create(runs, run_id, need="Track orders", work_type=work_type, topic_branch="feature/initial-setup")
    store.update_state(run_settings={"run_id": run_id, "need": "Track orders", "work_type": work_type,
                                     "repo": str(repo or tmp_path / "app"), "build_budget": 10.0, "runs_dir": str(runs),
                                     "topic": "feature/initial-setup"})
    return store


def modular_repo(root):
    """A repository shaped like AIMosaic (ADR-0001): a module with a src layout and the API app."""
    for rel in ("modules/x/src/x/__init__.py", "modules/x/tests/unit/test_x.py", "apps/api/src/api/main.py", "README.md"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    return root


def settings_component(tmp_path, monkeypatch, run_id="run-rs", repo="", **fields):
    """The Run Settings node outside Langflow; what it posts to the Playground is collected in `posted`."""
    pytest.importorskip("lfx")
    from platform_components.agentic_platform import run_settings as RS

    posted = []

    async def post(component, title, text, usage=None):
        posted.append(text)

    monkeypatch.setattr(RS, "post", post)
    comp = RS.AgenticRunSettingsComponent()
    values = {"need": "Track orders", "run_id": run_id, "work_type": "new_development", "repo": str(repo), "build_budget": 10.0,
              "prereq_mode": "Check only", "runs_dir": str(tmp_path / "runs"), **fields}
    for name, value in values.items():
        setattr(comp, name, value)
    return comp, posted


def test_the_dropdown_lists_auto_first_then_every_profile_and_maps_labels_back():
    pytest.importorskip("lfx")
    from platform_components.agentic_platform import run_settings as RS

    field = next(i for i in RS.AgenticRunSettingsComponent.inputs if i.name == "repo_layout")
    names = [i.name for i in RS.AgenticRunSettingsComponent.inputs]
    assert names.index("repo_layout") == names.index("repo") + 1  # right after Repository
    assert field.value == field.options[0] and field.value.startswith("Auto")
    assert [RS.layout_value(o) for o in field.options] == ["auto", *L.profile_names()]
    assert RS.layout_value(None) == "auto" and RS.layout_value("") == "auto" and RS.layout_value("nonsense") == "auto"
    assert RS.layout_value(MODULAR) == MODULAR  # a profile name sent as a tweak works too


async def test_run_settings_saves_the_chosen_layout_with_the_run_and_says_so(tmp_path, monkeypatch):
    label = next(lab for value, lab in PL.choices() if value == MODULAR)
    comp, posted = settings_component(tmp_path, monkeypatch, repo=tmp_path / "app", repo_layout=label)
    await comp.start()
    store = RunStore(tmp_path / "runs", "run-rs")
    saved = yaml.safe_load((store.path / "overrides" / "layout.yaml").read_text(encoding="utf-8"))
    assert saved["name"] == MODULAR and saved["source"] == "chosen in Run Settings"
    assert store.load_state()["run_settings"]["repo_layout"] == MODULAR
    assert "Repository layout: modular-monorepo (chosen in Run Settings)" in posted[0]
    assert "modules/{module}/src/{package}/" in posted[0] and "modules" in posted[0].split("**Where the outputs are**")[1]

    # continuing the run with another choice keeps the layout it started with
    comp.repo_layout = next(lab for value, lab in PL.choices() if value == L.DEFAULT)
    await comp.start()
    assert PL.run_layout(store)["name"] == MODULAR and store.load_state()["run_settings"]["repo_layout"] == MODULAR
    assert "Repository layout (kept from the start of this run): modular-monorepo (chosen in Run Settings)" in posted[1]


async def test_auto_detects_a_modular_monorepo(tmp_path, monkeypatch):
    repo = modular_repo(tmp_path / "mosaic")
    comp, posted = settings_component(tmp_path, monkeypatch, run_id="run-auto", repo=repo)  # Repository layout left at Auto
    await comp.start()
    store = RunStore(tmp_path / "runs", "run-auto")
    layout = PL.run_layout(store)
    assert layout["name"] == MODULAR and layout["source"].startswith("detected in the repository")
    assert "Repository layout: modular-monorepo (detected in the repository" in posted[0]


async def test_auto_on_a_new_folder_is_the_platform_default(tmp_path, monkeypatch):
    comp, posted = settings_component(tmp_path, monkeypatch, run_id="run-def", repo=tmp_path / "new-app")
    await comp.start()
    store = RunStore(tmp_path / "runs", "run-def")
    assert PL.run_layout(store)["name"] == L.DEFAULT
    assert "Repository layout: python-web-v1 (the platform default)" in posted[0]
    assert "| Repository layout |" not in N.output_map(store)  # the default layout adds no row to the output map


def test_output_map_follows_a_modular_layout(tmp_path):
    store = make_store(tmp_path)
    PL.start_run(store, MODULAR, str(tmp_path / "app"))
    text = N.output_map(store)
    app = tmp_path / "app"
    assert "| Repository layout | modular-monorepo (chosen in Run Settings) |" in text
    assert str(app / "modules" / "<module>" / "src" / "<package>") in text  # no architecture yet: the pattern
    assert str(app / "apps" / "api" / "src" / "api" / "middleware") in text and str(app / "apps" / "api" / "tests") in text
    assert "infra/docker/api.Dockerfile, infra/local/compose.yaml, apps/api/requirements.txt, config/env/api/.env.example" in text
    assert str(app / "infra" / "terraform" / "envs" / "local") in text and "CI/CD workflows are not changed" in text
    assert "not published: this layout keeps the run's documents in the run folder" in text
    assert str(app / "backend" / "app") not in text and str(app / "docs") not in text

    layout = {k: v for k, v in PL.run_layout(store).items() if k != "source"}
    store.write_artifact("architecture_approved", {"layout": layout, "components": [
        {"id": "C1", "name": "Orders", "kind": "backend", "module_path": "modules/orders/src/orders/"},
        {"id": "C2", "name": "Billing", "kind": "backend", "module_path": "modules/billing/src/billing/"},
        {"id": "C3", "name": "Orders UI", "kind": "frontend", "module_path": "apps/web/features/orders/src/"}]})
    text = N.output_map(store)
    assert str(app / "modules" / "orders" / "src" / "orders") in text and str(app / "modules" / "billing" / "src" / "billing") in text
    assert str(app / "modules" / "orders" / "tests") in text and str(app / "apps" / "web" / "features" / "orders" / "src") in text
    assert "<module>" not in text and "| Integrations |" not in text  # the architecture has no integration component


def test_output_map_is_unchanged_for_the_default_layout(tmp_path):
    store = make_store(tmp_path)
    PL.start_run(store, "auto", str(tmp_path / "app"))
    app = tmp_path / "app"
    rows = [line for line in N.output_map(store).splitlines() if line.startswith("| ") and "Output" not in line]
    assert rows[1:10] == [
        f"| Backend code | `{app / 'backend' / 'app'}` |", f"| Frontend | `{app / 'frontend'}` |",
        f"| Middleware | `{app / 'backend' / 'app' / 'middleware'}` |", f"| Integrations | `{app / 'backend' / 'app' / 'integrations'}` |",
        f"| Tests | `{app / 'tests'}` |",
        f"| Packaging (Deliver) | `{app}` : Dockerfile, compose.yaml, requirements.txt, .env.example, RELEASE_NOTES.md |",
        f"| Infrastructure / CI/CD (Release) | `{app / 'infra'}` on branch `infra/…`; `{app / '.github' / 'workflows'}` on `cicd/…` |",
        f"| Project memory | `{app / '.agentic' / 'memory'}` |",
        f"| Documents in the app | `{app / 'docs'}` (approved copies, committed on `feature/initial-setup`) |"]


def _docs(store):
    (store.path / "docs" / "architecture").mkdir(parents=True)
    (store.path / "docs" / "urs.md").write_text("# URS\n", encoding="utf-8")
    (store.path / "docs" / "architecture" / "overview.md").write_text("# Architecture\n", encoding="utf-8")


def test_a_layout_without_a_docs_folder_publishes_nothing(tmp_path):
    from platform_core.workspace import Workspace

    store = make_store(tmp_path)
    _docs(store)
    ws = Workspace(tmp_path / "app", tmp_path / "wt", "feature/initial-setup")
    ws.init_new("Mosaic")
    PL.start_run(store, MODULAR, str(ws.repo))
    before = ws.git("rev-parse", "feature/initial-setup")
    assert N.publish_docs(store, ws, "design approved") == []
    assert ws.git("rev-parse", "feature/initial-setup") == before and not (ws.repo / "docs").exists()


def test_the_repositorys_own_layout_file_moves_the_documents(tmp_path):
    from platform_core.workspace import Workspace

    store = make_store(tmp_path)
    _docs(store)
    ws = Workspace(tmp_path / "app", tmp_path / "wt", "feature/initial-setup")
    ws.init_new("Handbook")
    (ws.repo / ".agentic" / "layout.yaml").write_text("extends: python-web-v1\ndocs: {root: handbook/, fallback: null}\n",
                                                     encoding="utf-8")
    (ws.repo / "handbook" / "architecture").mkdir(parents=True)
    (ws.repo / "handbook" / "architecture" / "overview.md").write_text("# Hand-written\n", encoding="utf-8")
    ws.git("add", "-A")
    ws.git("commit", "-q", "-m", "docs: our handbook")
    layout, source = PL.start_run(store, MODULAR, str(ws.repo))  # the repository's file wins over the Run Settings choice
    assert source == f"the repository's {PL.LAYOUT_FILE}" and layout["docs"]["root"] == "handbook/"
    assert N.publish_docs(store, ws, "design approved") == ["handbook/urs.md"]  # no fallback: the project's own file is kept
    assert (ws.repo / "handbook" / "architecture" / "overview.md").read_text(encoding="utf-8") == "# Hand-written\n"
    assert "handbook/urs.md" in ws.git("ls-tree", "-r", "--name-only", "feature/initial-setup").splitlines()
    assert str(ws.repo / "handbook") in N.output_map(store)


def test_g_stack_shows_the_runs_layout(tmp_path):
    from platform_core.inbox.server import SKILLS_PAGE
    from platform_core.scheduler import TaskContext, TaskSpec

    store = make_store(tmp_path)
    assert O.listing(store)["layout"]["name"] == L.DEFAULT  # a run started before layouts: the default
    PL.start_run(store, MODULAR, str(tmp_path / "app"))
    view = O.listing(store)["layout"]
    assert view["name"] == MODULAR and view["source"] == "chosen in Run Settings"
    assert view["code"]["backend"] == ["modules/{module}/src/{package}/"]
    md = O.review_markdown(store)
    assert "**Repository layout**: modular-monorepo (chosen in Run Settings)" in md and "- backend: `modules/{module}/src/{package}/`" in md
    assert O.snapshot(store)["layout"]["name"] == MODULAR
    outcome = asyncio.run(O.stack_executor(store)(TaskContext("r", TaskSpec("stack", "S3b", "platform"), 1, None)))
    assert "repository layout modular-monorepo" in outcome.summary
    layout = {k: v for k, v in PL.run_layout(store).items() if k != "source"}
    store.write_artifact("architecture_approved", {"layout": layout, "components": []})
    assert O.layout_view(store)["source"] == "chosen in Run Settings"  # the architecture's copy: the source saved at the start
    assert 'id="layout"' in SKILLS_PAGE and "renderLayout(d)" in SKILLS_PAGE
