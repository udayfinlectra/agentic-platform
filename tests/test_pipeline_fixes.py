"""Review fixes in the GUI pipeline: S3c counted as done for runs that passed it without a brand, project memory kept out of a
repository whose layout says memory: false, the layout's topic branch (agent/<run-id>), Logo and brand fixed for a run, a
refused G-BRAND approve leaving no record, the G-BRAND hint, and the run page's brand chooser state."""

import json
from types import SimpleNamespace

import pytest

from governance import layout as L
from governance.git_naming import GitRules, for_layout, topic_branch, validate_branch
from platform_core import gui_pipeline as N
from platform_core.gates import GateDecision
from platform_core.layout import LAYOUT_FILE, save_for_run
from platform_core.memory import MEMORY_DIR, MemoryKeeper, memory_enabled
from platform_core.runstore import RunStore
from platform_core.scheduler import TaskContext, TaskSpec
from platform_core.stages import brand as B
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.intake import IntakeStage, check_intake, finalize_on_approval, inspect_repo, intake_executor
from platform_core.workspace import Workspace
from tests import test_brand_stage as BT
from tests import test_intake_delta as I
from tests import test_requirements_stage as R
from tests.test_layout_gui import settings_component

RULES = GitRules.load()
MODULAR = L.load_profile("modular-monorepo")
DEFAULT = L.load_profile(L.DEFAULT)


def run_of(tmp_path, run_id="run-fx", **over):
    return {"run_id": run_id, "need": "Track orders", "work_type": "new_development", "repo": "", "build_budget": 10.0,
            "runs_dir": str(tmp_path / "runs"), "topic": "feature/initial-setup", **over}


def store_of(tmp_path, run_id="run-fx", **settings):
    run = run_of(tmp_path, run_id, **settings)
    store = N.store_for(run)
    store.update_state(run_settings=run)
    return store, run


# ---- finding 2: S3c done for runs that passed it without brand_approved -------------------------------------------------


def test_a_finished_run_from_before_s3c_shows_as_done(tmp_path):
    store, _ = store_of(tmp_path)
    for stage, (_, _, art) in N.STAGES.items():
        if stage in N.PLAN_STAGES["delivery"] and stage != "S3c":
            store.write_artifact(art, {"approved_by": "po"})
    store.update_state(build_done=True, deliver_done=True, release_done=True)
    card = N.run_card(tmp_path / "runs", store.run_id)
    assert card["status"] == "done" and card["done"] == card["total"] == 10
    assert "10 of 10 stages done" in N.overall_progress(store, "delivery")
    assert "| S3c | Logo & brand | G-BRAND | approved |" in N.run_plan_table(store, "delivery")


def test_s3c_is_open_until_it_runs_when_the_run_uses_a_brand(tmp_path):
    store, _ = store_of(tmp_path, brand_mode="auto")
    store.write_artifact("stack_and_skills_approved", {"approved_by": "po"})
    assert not N.stage_done(store, "S3c")
    store.update_state(run_settings={**store.load_state()["run_settings"], "brand_mode": "none"})
    assert N.stage_done(store, "S3c")  # None: passed as soon as G-STACK is behind it
    fresh, _ = store_of(tmp_path, run_id="run-new")
    assert not N.stage_done(fresh, "S3c")  # a new run is not counted ahead of time


# ---- finding 3: memory: false -------------------------------------------------------------------------------------------


def _repo_with_topic(tmp_path, topic):
    ws = Workspace(tmp_path / "repo", tmp_path / "wt", topic, RULES)
    ws.init_new("AIMosaic")
    ws.ensure_topic()
    return ws


def _arch(layout):
    return {"stack": {"backend": "fastapi"}, "layout": layout, "endpoints": [], "data_model": [], "threats": [],
            "components": [{"id": "COMP-01", "name": "Identity", "kind": "backend", "module_path": "modules/identity/src/identity/",
                            "responsibility": "users"}]}


def test_a_layout_with_memory_false_commits_nothing_under_agentic(tmp_path):
    assert memory_enabled(DEFAULT) and not memory_enabled(MODULAR) and memory_enabled({})
    store = RunStore.create(tmp_path / "runs", "run-m", work_type="enhancement", topic_branch="agent/run-m")
    save_for_run(store, MODULAR, "chosen in Run Settings")
    ws = _repo_with_topic(tmp_path, "agent/run-m")
    before, files_before = ws.head(ws.topic), ws.git("ls-tree", "-r", "--name-only", ws.topic)
    (store.path / "memory").mkdir(parents=True, exist_ok=True)
    (store.path / "memory" / "S1-intake.md").write_text("# S1 Intake\n", encoding="utf-8")
    store.write_artifact("architecture_approved", _arch(MODULAR))
    keeper = MemoryKeeper(store)
    assert not keeper.enabled and keeper.render(ws.repo) == {}
    assert keeper.flush(ws) is None and ws.head(ws.topic) == before
    tracked = ws.git("ls-tree", "-r", "--name-only", ws.topic)
    assert tracked == files_before and LAYOUT_FILE not in tracked.splitlines()
    assert not (ws.repo / MEMORY_DIR / "runs").exists() and not (ws.repo / MEMORY_DIR / "state.json").exists()


def test_the_default_layout_still_commits_project_memory(tmp_path):
    store = RunStore.create(tmp_path / "runs", "run-d", work_type="enhancement", topic_branch="feature/sso")
    ws = _repo_with_topic(tmp_path, "feature/sso")
    store.write_artifact("architecture_approved", _arch(DEFAULT))
    assert MemoryKeeper(store).enabled and MemoryKeeper(store).flush(ws)
    assert "run-d" in ws.git("show", f"{ws.topic}:{MEMORY_DIR}/state.json")


def test_the_output_map_says_where_project_memory_is(tmp_path):
    store, _ = store_of(tmp_path, repo=str(tmp_path / "app"))
    assert f"| Project memory | `{tmp_path / 'app' / '.agentic' / 'memory'}` |" in N.output_map(store)
    save_for_run(store, MODULAR, "chosen in Run Settings")
    assert "| Project memory | not committed: this layout keeps project memory" in N.output_map(store)


# ---- finding 7: the layout's topic branch ---------------------------------------------------------------------------------


def test_a_layout_topic_template_names_every_work_types_branch():
    assert for_layout(RULES, DEFAULT, "run-1") is RULES  # python-web-v1: config/git.yaml as before
    assert topic_branch(RULES, "enhancement", "Leave email") == "feature/leave-email"
    rules = for_layout(RULES, MODULAR, "Run_20261130-101010")
    for wt in ("new_development", "enhancement", "bug_fix", "hot_fix"):
        assert topic_branch(rules, wt, "Leave email") == "agent/run-20261130-101010"
    assert validate_branch(rules, "agent/run-20261130-101010") == []
    assert validate_branch(rules, "agent/run-20261130-101010--t-01") == []
    assert validate_branch(rules, "feature/leave-email")  # not this repository's rule
    with pytest.raises(ValueError, match="run_id"):
        topic_branch(for_layout(RULES, MODULAR, ""), "enhancement", "x")
    with pytest.raises(ValueError, match="unknown field"):
        topic_branch(for_layout(RULES, {"git": {"topic": "agent/{who}"}}, "run-1"), "enhancement", "x")


def test_n02_accepts_the_layout_branch_and_n05_ignores_other_runs(tmp_path):
    ws = I.existing_repo(tmp_path)
    ws.git("branch", "agent/run-20261129-090000")  # another run of the same kind: not an overlap
    rules = for_layout(RULES, MODULAR, "run-20261130-101010")
    stage = IntakeStage(GatewayCaller(R.gateway_with(I.intake_script([I.classification()]))), rules=rules)
    intake = stage.assemble(I.classification(), None, inspect_repo(ws.repo, RULES))
    assert intake["topic_branch"] == "agent/run-20261130-101010"
    results = {r.id: r for r in check_intake(intake, inspect_repo(ws.repo, RULES), rules, intake["topic_branch"])}
    assert results["N02"].ok and results["N05"].ok and results["N03"].ok


async def test_intake_and_g_intake_use_the_runs_layout_branch(tmp_path):
    ws = I.existing_repo(tmp_path)
    store = RunStore.create(tmp_path / "runs", "run-agent", need="email", work_type="enhancement", topic_branch="")
    save_for_run(store, MODULAR, "chosen in Run Settings")
    stage = IntakeStage(GatewayCaller(R.gateway_with(I.intake_script([I.classification()]))))
    outcome = await intake_executor(stage, store, "Email the manager", ws.repo, hint="enhancement")(
        TaskContext(store.run_id, TaskSpec("s1", "S1", "a11-intake"), 1, None))
    intake = outcome.artifacts["intake"]
    assert intake["topic_branch"] == "agent/run-agent"
    store.write_artifact("intake", intake)
    finalize_on_approval(store)("S1", GateDecision("approve", "lead", data={"work_type": "bug_fix", "name": "manager email"}))
    assert store.read_artifact("intake_approved")["topic_branch"] == "agent/run-agent"
    assert store.load_state()["topic_branch"] == "agent/run-agent"


async def test_g_intake_keeps_config_branches_for_the_default_layout(tmp_path):
    store = RunStore.create(tmp_path / "runs", "run-plain", need="email", work_type="enhancement", topic_branch="")
    intake = {"work_type": "enhancement", "name": "leave-email", "topic_branch": "feature/leave-email", "base_branch": "development",
              "pr_into": "development", "summary": "s", "scope_in": [], "scope_out": [], "affected_modules": [], "risks": [],
              "questions": []}
    store.write_artifact("intake", intake)
    finalize_on_approval(store)("S1", GateDecision("approve", "lead", data={"name": "manager email"}))
    assert store.read_artifact("intake_approved")["topic_branch"] == "feature/manager-email"


async def test_run_settings_names_the_topic_from_the_layout(tmp_path, monkeypatch):
    from platform_core import layout as PL

    label = next(lab for value, lab in PL.choices() if value == "modular-monorepo")
    comp, _ = settings_component(tmp_path, monkeypatch, run_id="run-mm", repo=tmp_path / "app", repo_layout=label, work_type="enhancement")
    (tmp_path / "app").mkdir()
    await comp.start()
    assert RunStore(tmp_path / "runs", "run-mm").load_state()["run_settings"]["topic"] == "agent/run-mm"
    plain, _ = settings_component(tmp_path, monkeypatch, run_id="run-pw", repo=tmp_path / "app2")
    await plain.start()
    assert RunStore(tmp_path / "runs", "run-pw").load_state()["run_settings"]["topic"] == "feature/initial-setup"


# ---- findings 9 / 21: Logo and brand fixed for the run -----------------------------------------------------------------------


async def test_a_continuing_run_keeps_its_logo_and_brand_choice(tmp_path, monkeypatch):
    comp, posted = settings_component(tmp_path, monkeypatch, run_id="run-br", repo=tmp_path / "app",
                                      brand_mode="Auto: generate 4 concepts to choose from")
    await comp.start()
    assert "Logo and brand: Auto: generate 4 concepts" in posted[-1]
    comp.brand_mode, comp.brand_location = "None", "C:/elsewhere"
    await comp.start()
    settings = RunStore(tmp_path / "runs", "run-br").load_state()["run_settings"]
    assert settings["brand_mode"] == "auto" and settings["brand_location"] == ""
    assert "Logo and brand (kept from the start of this run; use a new Run ID to change it): Auto" in posted[-1]


def test_skip_never_writes_a_none_approval_over_made_concepts(tmp_path):
    store, run = store_of(tmp_path, brand_mode="none")
    store.write_artifact("brand", {"mode": "auto", "concepts": [BT.concept(i) for i in range(1, 5)]})
    assert N.brand_settings(store, run)["brand_mode"] == "auto"
    assert N.skip_reason(store, "S3c", run) is None and not N.has(store, "brand_approved")
    plain, run2 = store_of(tmp_path, run_id="run-none", brand_mode="none")
    assert N.skip_reason(plain, "S3c", run2) and plain.read_artifact("brand_approved")["mode"] == "none"


# ---- finding 10: a refused G-BRAND approve leaves no record ------------------------------------------------------------------


def test_an_approve_without_a_chosen_concept_leaves_no_decision_record(tmp_path):
    store, run = store_of(tmp_path, brand_mode="auto")
    store.write_artifact("urs_approved", {"title": "AIMosaic", "summary": "s", "actors": []})
    store.write_artifact("brand", {"mode": "auto", "concepts": [BT.concept(i) for i in range(1, 5)]})
    pack = {"run": run, "stage": "S3c", "gate": "G-BRAND", "round": 1, "artifacts": {}}
    approve =SimpleNamespace(run_id="lf-1", human_input_decisions={"gate_s3c:lf-1": {"action_id": "approve", "reviewer": "po"}})
    with pytest.raises(ValueError, match="no concept chosen"):
        N.record_previous(pack, approve)
    record = store.path / "approvals" / "G-BRAND-decision-r1.json"
    assert not record.exists() and not N.has(store, "brand_approved")
    B.choose(store, 2, "po")
    N.record_previous(pack, approve)
    assert json.loads(record.read_text(encoding="utf-8"))["decision"] == "approve"
    assert store.read_artifact("brand_approved")["concept"] == 2


# ---- nits: G-BRAND hint, run page chooser ------------------------------------------------------------------------------------


def test_the_g_brand_card_says_what_to_review(tmp_path):
    text = N.pack_text({"run": run_of(tmp_path), "stage": "S3c", "gate": "G-BRAND", "summary": "4 concepts"})
    assert "To review: Choose a concept (or check your own files) on the run page" in text


def test_the_brand_chooser_keeps_its_state_and_ignores_stale_fetches():
    from platform_core.inbox import outputs_page as O

    page = next(v for v in vars(O).values() if isinstance(v, str) and "brandChooser" in v)
    chooser = page.split("async function brandChooser", 1)[1].split("async function renderDoc", 1)[0]
    assert "seq !== renderSeq" in chooser and "const seq = ++renderSeq" in page  # a newer render wins
    assert "memo.typed" in chooser and "memo.msg" in chooser  # typed path and message survive a re-render
    location = chooser.split("/api/brand/location", 1)[1]
    assert location.count('shown = ""') == 1  # only a passed check re-renders (to show the new files)
    assert 'if (!res.problems.length) { memo.typed = null; if (shown === forKey) { shown = ""; renderDoc(); } return; }' in location
    assert "msg.textContent = memo.msg;  // a failed check keeps" in location
