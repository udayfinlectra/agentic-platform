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


def test_writes_and_reads_survive_a_file_held_open_by_another_process(tmp_path, monkeypatch):
    """Windows refuses to replace or open state.json for a moment while another process reads it (the Inbox, the run page):
    the run store retries instead of failing the stage (poc-0003's Build failed on this after all its gates were approved)."""
    from pathlib import Path

    from platform_core import runstore

    store = RunStore.create(tmp_path, "run-lock", need="x", work_type="new_development", topic_branch="")
    real_replace, real_read = Path.replace, Path.read_text
    refusals = {"replace": 2, "read": 1}

    def flaky_replace(self, target):
        if refusals["replace"]:
            refusals["replace"] -= 1
            raise PermissionError(5, "Access is denied")
        return real_replace(self, target)

    def flaky_read(self, *args, **kwargs):
        if self.name == "state.json" and refusals["read"]:
            refusals["read"] -= 1
            raise PermissionError(5, "Access is denied")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(runstore, "RETRY_STEP_S", 0.001)
    monkeypatch.setattr(Path, "replace", flaky_replace)
    monkeypatch.setattr(Path, "read_text", flaky_read)
    store.update_state(build_done=True)
    assert refusals == {"replace": 0, "read": 0} and store.load_state()["build_done"] is True
    assert not list(store.path.glob("*.tmp"))  # each writer's temporary file is gone


def test_a_write_that_keeps_failing_still_raises_and_leaves_no_temp_file(tmp_path, monkeypatch):
    from pathlib import Path

    import pytest

    from platform_core import runstore

    store = RunStore.create(tmp_path, "run-lock2", need="x", work_type="new_development", topic_branch="")
    monkeypatch.setattr(runstore, "RETRY_S", 0.02)
    monkeypatch.setattr(runstore, "RETRY_STEP_S", 0.001)
    monkeypatch.setattr(Path, "replace", lambda self, target: (_ for _ in ()).throw(PermissionError(5, "Access is denied")))
    with pytest.raises(PermissionError):
        store.update_state(x=1)
    assert not list(store.path.glob("*.tmp"))
