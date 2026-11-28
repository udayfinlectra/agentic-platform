"""The flow files in workflows/langflow (loaded by Langflow when it starts) are exactly what the code builds."""

import json
import re
from pathlib import Path

import pytest

pytest.importorskip("lfx")

from platform_core.langflow.flows import FLOW_FILES, all_flows, export_flows

ROOT = Path(__file__).resolve().parents[1]
REGENERATE = "run: .venv\\Scripts\\python.exe -m platform_core.langflow.setup --export-only (then commit workflows/langflow)"


@pytest.fixture(scope="module")
def flows():
    return all_flows()


def test_flow_files_match_the_code(flows):
    for name, dump in flows.items():
        path = FLOW_FILES / f"{name}.json"
        assert path.exists(), f"{path.name} is missing; {REGENERATE}"
        assert json.loads(path.read_text(encoding="utf-8")) == json.loads(json.dumps(dump)), f"{path.name} is out of date; {REGENERATE}"
    extra = {p.stem for p in FLOW_FILES.glob("*.json")} - set(flows)
    assert not extra, f"flow files with no flow in the code: {sorted(extra)}"


def test_flow_files_are_portable_and_hold_no_secrets():
    for path in FLOW_FILES.glob("*.json"):
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        assert data["name"] == path.stem and data["data"]["nodes"] and "id" not in data  # matched by name, never by a fixed id
        assert data["locked"] is True, f"{path.name} should open read-only"
        assert str(ROOT) not in text and str(ROOT).replace("\\", "\\\\") not in text, f"{path.name} holds this machine's path"
        secrets = re.findall(r'"(\w*(?:api_key|password|secret|token)\w*)": "([^"]{6,})"', text, re.IGNORECASE)
        assert not secrets, f"{path.name} holds values for {[k for k, _ in secrets]}"


def test_export_writes_every_flow_and_leaves_current_files_alone(tmp_path):
    first = export_flows(tmp_path)
    assert sorted(p.name for p in first.values()) == sorted(f"{n}.json" for n in all_flows())
    stamps = {p: p.stat().st_mtime_ns for p in first.values()}
    export_flows(tmp_path)
    assert {p: p.stat().st_mtime_ns for p in first.values()} == stamps


def test_gate_outputs_keep_human_inputs_own_order(flows):
    """The canvas labels a gate's first outputs with Human Input's own outputs (Approve, Reject) by position, so those stay
    first; any other order showed "Reject" on the Request Changes output."""
    for dump in flows.values():
        for node in dump["data"]["nodes"]:
            if node["data"].get("type") != "HumanInput":
                continue
            names = [o["name"] for o in node["data"]["node"]["outputs"]]
            assert names[:2] == ["branch_approve", "branch_reject"], (dump["name"], node["id"], names)
            labels = [o["display_name"] for o in node["data"]["node"]["outputs"]]
            assert len(set(labels)) == len(labels) and node["data"]["node"]["template"]["decisions"]["real_time_refresh"] is False
