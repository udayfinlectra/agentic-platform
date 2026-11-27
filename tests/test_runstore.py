import pytest

from platform_core.runstore import RunStore, sha256_of


def test_create_state_artifacts_and_events(tmp_path):
    store = RunStore.create(tmp_path, "run-0001", need="leave app")
    assert store.load_state()["status"] == "created"
    digest = store.write_artifact("urs", {"items": ["URS-001"]})
    assert digest == sha256_of({"items": ["URS-001"]}) == store.artifact_hash("urs")
    store.update_state(status="executing")
    assert store.load_state()["status"] == "executing" and store.load_state()["need"] == "leave app"
    store.append_event({"event": "x"})
    assert store.events()[0]["event"] == "x"


def test_hash_is_independent_of_key_order():
    assert sha256_of({"a": 1, "b": 2}) == sha256_of({"b": 2, "a": 1})


def test_approvals_are_append_only(tmp_path):
    store = RunStore.create(tmp_path, "run-0002")
    store.write_gate_request("G-URS", 1, {"summary": "s"})
    with pytest.raises(FileExistsError):
        store.write_gate_request("G-URS", 1, {"summary": "again"})
    store.write_gate_request("G-URS", 2, {"summary": "round 2"})
    assert store.gate_rounds("G-URS") == 2


@pytest.mark.parametrize("bad", ["../escape", "a/b", "", ".hidden"])
def test_unsafe_names_are_rejected(tmp_path, bad):
    with pytest.raises(ValueError):
        RunStore(tmp_path, bad)


def test_duplicate_run_is_rejected(tmp_path):
    RunStore.create(tmp_path, "run-0003")
    with pytest.raises(FileExistsError):
        RunStore.create(tmp_path, "run-0003")
