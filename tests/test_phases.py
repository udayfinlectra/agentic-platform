"""Phase entry points: a run store filled by the design phase drives the build phase on a repo created for it."""

import pytest

from platform_core.gates import ScriptedGates
from platform_core.phases import run_build_phase, workspace_for
from platform_core.runstore import RunStore
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.plan import PlanStage, derive_skeleton
from tests import test_architecture_stage as A
from tests import test_build_stages as B
from tests import test_requirements_stage as R


async def designed_store(tmp_path, work_type="new_development"):
    arch, _ = await A.designed()
    store = RunStore.create(tmp_path / "runs", "run-1", work_type=work_type, topic_branch="feature/initial-setup")
    store.write_artifact("urs_approved", {**R.APPROVED_URS, "title": "Leave requests"})
    store.write_artifact("architecture_approved", arch)
    store.write_artifact("requirements_approved", R.assembled())
    skeleton = derive_skeleton(arch)
    refinement = {"tasks": [{"task_id": t["id"], "description": "", "budget_usd": 0.5, "skills": t["allowed_skills"]} for t in skeleton],
                  "risks": [], "assumptions": []}
    store.write_artifact("run_plan_approved", PlanStage(GatewayCaller(R.gateway_with(lambda c: None))).assemble(
        "run-1", work_type, "feature/initial-setup", 10.0, skeleton, refinement))
    return store


async def test_build_phase_runs_from_the_approved_plan_on_a_new_repo(tmp_path):
    store = await designed_store(tmp_path)
    ws = workspace_for(store, tmp_path / "leave-app", worktree_root=tmp_path / "wt")
    assert {"main", "development", "feature/initial-setup"} <= ws.branches()
    assert "Leave requests" in (tmp_path / "leave-app" / "README.md").read_text(encoding="utf-8")
    script, _ = B.make_script()
    result = await run_build_phase(store, ws, GatewayCaller(R.gateway_with(script)), ScriptedGates())
    assert result.status == "completed", result.reason
    assert any(p.startswith("backend/") for p in ws.files_on_topic()) and any(p.startswith("tests/") for p in ws.files_on_topic())
    assert workspace_for(store, tmp_path / "leave-app", worktree_root=tmp_path / "wt").topic == "feature/initial-setup"  # reuse


async def test_only_new_development_creates_a_repo(tmp_path):
    store = await designed_store(tmp_path, work_type="enhancement")
    with pytest.raises(FileNotFoundError, match="only new development"):
        workspace_for(store, tmp_path / "missing", worktree_root=tmp_path / "wt")
