"""Flows the platform uploads to Langflow, built in code with lfx (as in the P1 spike).

task flow:  Chat Input (task input) -> LLM Agent (agent_id etc. set per job via tweaks) -> Chat Output (JSON)
gate flow:  Chat Input (review pack) -> Human Input (decisions) -> one Chat Output per decision
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

TASK_FLOW = "agentic-task"
STAGE_GATE_FLOW = "agentic-stage-gate"
BUDGET_GATE_FLOW = "agentic-budget-gate"
STAGE_DECISIONS = ("Approve", "Request Changes", "Reject")
# GUI pipeline gates: Rerun (rework now), Restart (new run from S1), Stop (review again later) on top of the stage choices
PIPELINE_DECISIONS = ("Approve", "Request Changes", "Rerun", "Restart", "Stop", "Reject")
BUDGET_DECISIONS = ("Raise Budget", "Stop")
AGENT_NODE = "agent"


def action_id(label: str) -> str:
    return label.strip().lower().replace(" ", "_")


def handle_string(handle: dict[str, Any]) -> str:
    """The Langflow editor's handle encoding: JSON with sorted keys, no spaces, `"` written as `œ`."""
    import json

    return json.dumps(handle, sort_keys=True, separators=(",", ":"), ensure_ascii=False).replace('"', "œ")


def editor_ready(dump: dict[str, Any]) -> dict[str, Any]:
    """Make a flow built with lfx editable on the canvas.

    `Graph.dump()` keeps each connection only under edge["data"], which the run API accepts, but the editor also needs the
    encoded `sourceHandle` / `targetHandle` strings and an `id`, and it drops any connection whose target handle does not
    equal what it builds from the target field ({fieldName, id, inputTypes, type} with the field's real type, e.g. "str",
    not "FieldTypes.TEXT"). Without this the canvas shows the nodes but removes every connection.
    """
    nodes = {n["id"]: n for n in dump["data"]["nodes"]}
    for node in nodes.values():
        node.setdefault("type", "genericNode")
        node.setdefault("position", {"x": 0, "y": 0})
        inner = node["data"].get("node", {})
        node["data"].setdefault("display_name", inner.get("display_name", node["id"]))
        node["data"].setdefault("description", inner.get("description", ""))
    for edge in dump["data"]["edges"]:
        src, tgt = nodes[edge["source"]], nodes[edge["target"]]
        sh, th = dict(edge["data"]["sourceHandle"]), dict(edge["data"]["targetHandle"])
        field = tgt["data"]["node"]["template"][th["fieldName"]]
        target = {"fieldName": th["fieldName"], "id": tgt["id"], "inputTypes": field.get("input_types"), "type": field.get("type")}
        if field.get("proxy"):
            target["proxy"] = {"id": field["proxy"]["id"], "field": field["proxy"]["field"]}
        output = next((o for o in src["data"]["node"].get("outputs", []) if o.get("name") == sh["name"]), {})
        source = {"dataType": src["data"].get("type", sh.get("dataType")), "id": src["id"], "name": sh["name"],
                  "output_types": output.get("types") or sh.get("output_types") or []}
        edge["data"] = {"sourceHandle": source, "targetHandle": target}
        edge["sourceHandle"], edge["targetHandle"] = handle_string(source), handle_string(target)
        edge["id"] = f"reactflow__edge-{src['id']}{edge['sourceHandle']}-{tgt['id']}{edge['targetHandle']}"
        edge.update(animated=False, className="", selected=False)
    _stable_in_editor(dump)
    return dump


def _stable_in_editor(dump: dict[str, Any]) -> None:
    """Store the flow exactly as the editor shows it, so opening it does not mark it as changed (no "unsaved changes" or
    "Leave site?" prompts just for looking at it).

    On opening a flow the editor refreshes every field that has real_time_refresh, a value and no options; for the Human
    Input gates that is "decisions", and the refresh stamps the node with this database's flow id and the time, so the
    canvas never equals the stored flow. The refresh only rebuilds the gate's outputs from its decisions, which are already
    built here, so it is switched off for that field. The editor also adds a default viewport.

    The gate outputs keep the order the node is built with: Human Input's own outputs (Approve, Reject) first, then the other
    decisions. The canvas labels the first outputs with the component's own output names by position, so putting another
    decision second showed "Reject" on the Request Changes output (twice "Reject", no "Request Changes").

    A node with several outputs that are not grouped shows one at a time (`selected_output`); without it the editor takes the
    first and drops connections from the others (the LLM Agent's "message" output in agentic-task), so the output a
    connection leaves from is selected.
    """
    used: dict[str, set[str]] = {}
    for edge in dump["data"]["edges"]:
        used.setdefault(edge["source"], set()).add(edge["data"]["sourceHandle"]["name"])
    for node in dump["data"]["nodes"]:
        outputs = node["data"].get("node", {}).get("outputs", [])
        if len(outputs) > 1 and not any(o.get("group_outputs") for o in outputs) and len(used.get(node["id"], ())) == 1:
            node["data"]["selected_output"] = next(iter(used[node["id"]]))
    for node in dump["data"]["nodes"]:
        inner = node["data"].get("node", {})
        if node["data"].get("type") != "HumanInput" or "decisions" not in inner.get("template", {}):
            continue
        inner["template"]["decisions"]["real_time_refresh"] = False
    dump["data"].setdefault("viewport", {"x": 0, "y": 0, "zoom": 1})


def task_flow() -> dict[str, Any]:
    from lfx.components.input_output import ChatInput, ChatOutput
    from lfx.graph import Graph

    from platform_components.agentic_platform.llm_agent import LLMAgentComponent

    task_input, agent, out = ChatInput(_id="input"), LLMAgentComponent(_id=AGENT_NODE), ChatOutput(_id="out")
    graph = Graph()
    for component in (task_input, agent, out):
        graph.add_component(component)
    graph.add_component_edge("input", ("message", "user_input"), AGENT_NODE)
    graph.add_component_edge(AGENT_NODE, ("message", "input_value"), "out")
    graph.prepare()
    return editor_ready(graph.dump(name=TASK_FLOW, description="agentic-platform: one task through the LLM gateway"))


def gate_flow(name: str, decisions: tuple[str, ...]) -> dict[str, Any]:
    from lfx.components.flow_controls.human_input import HumanInput
    from lfx.components.input_output import ChatInput, ChatOutput
    from lfx.graph import Graph
    from lfx.io import Output

    review = ChatInput(_id="review")
    gate = HumanInput(_id="gate")
    gate.set(decisions=list(decisions))
    # The GUI rebuilds one branch output per decision; do the same in code.
    gate.outputs = [Output(display_name=d, name=f"branch_{action_id(d)}", method="route_branch", group_outputs=True)
                    for d in decisions]
    gate.map_outputs()
    gate._set_output_types(list(gate.get_outputs_map().values()))
    outs = {action_id(d): ChatOutput(_id=f"out_{action_id(d)}") for d in decisions}
    graph = Graph()
    for component in (review, gate, *outs.values()):
        graph.add_component(component)
    graph.add_component_edge("review", ("message", "prompt"), "gate")
    for aid, out in outs.items():
        graph.add_component_edge("gate", (f"branch_{aid}", "input_value"), out._id)
    graph.prepare()
    return editor_ready(graph.dump(name=name, description="agentic-platform: human approval gate"))


PIPELINE_FLOW = "agentic-delivery-pipeline"
BUGFIX_FLOW = "agentic-bug-fix"

# (kind, node id, setting) along the main path; every gate gets Request Changes / Reject outcomes under it
PIPELINES: dict[str, list[tuple[str, str, str]]] = {
    PIPELINE_FLOW: [("prereqs", "prereqs", "P"), ("stage", "s1", "S1"), ("gate", "gate_s1", "G-INTAKE"), ("stage", "s2", "S2"), ("gate", "gate_s2", "G-URS"),
                    ("stage", "s3", "S3"), ("gate", "gate_s3", "G-REQ"), ("stage", "s3b", "S3b"), ("gate", "gate_s3b", "G-STACK"),
                    ("stage", "s3c", "S3c"), ("gate", "gate_s3c", "G-BRAND"),
                    ("stage", "s4", "S4"), ("gate", "gate_s4", "G-ARCH"),
                    ("stage", "s5", "S5"), ("gate", "gate_s5", "G-PLAN"), ("phase", "build", "build"), ("phase", "deliver", "deliver"),
                    ("gate", "gate_deliver", "G-MERGE"), ("phase", "release", "release")],
    BUGFIX_FLOW: [("prereqs", "prereqs", "P"), ("stage", "s1", "S1"), ("gate", "gate_s1", "G-INTAKE"), ("stage", "s2b", "S2b"), ("gate", "gate_s2b", "G-BUG"),
                  ("stage", "s7b", "S7b"), ("gate", "gate_s7b", "G-FIX"), ("phase", "deliver", "deliver")],
}
DESCRIPTIONS = {
    PIPELINE_FLOW: "agentic-platform: need -> intake, URS, requirements, architecture, plan (each with its gate) -> build -> deliver -> "
                   "merge -> release. Type the need in the Playground; fill Run Settings first.",
    BUGFIX_FLOW: "agentic-platform: bug report -> intake, failing test and root cause, scoped fix (each with its gate) -> deliver. "
                 "Set Work type to bug_fix or hot_fix and the Repository in Run Settings.",
}
GATE_PROMPTS = {
    "G-INTAKE": "Work type, branch name and scope right?", "G-URS": "URS complete?", "G-REQ": "Requirements cover the URS?",
    "G-STACK": "Stack and skills right? (edit them in the Approval Inbox first)",
    "G-ARCH": "Architecture accepted (and external providers)?", "G-PLAN": "Build plan, scopes and budget accepted?",
    "G-MERGE": "Pull request merged into development? Approve to start the release (infra, CI/CD, apply).",
    "G-BUG": "Bug reproduced, root cause and fix plan accepted?", "G-FIX": "Fix stays in scope and the failing test passes?",
}


def pipeline_flow(name: str = PIPELINE_FLOW) -> dict[str, Any]:
    """The GUI agentic pipeline: one canvas node per stage / phase, a native Human Input node per gate."""
    from lfx.components.flow_controls.human_input import HumanInput
    from lfx.components.input_output import ChatInput, ChatOutput
    from lfx.graph import Graph
    from lfx.io import Output

    from platform_components.agentic_platform.document import AgenticDocumentComponent
    from platform_components.agentic_platform.gate_outcome import AgenticGateOutcomeComponent
    from platform_components.agentic_platform.phase import AgenticPhaseComponent
    from platform_components.agentic_platform.prerequisites import AgenticPrerequisitesComponent
    from platform_components.agentic_platform.run_settings import AgenticRunSettingsComponent
    from platform_components.agentic_platform.run_summary import AgenticRunSummaryComponent
    from platform_components.agentic_platform.stage import AgenticStageComponent

    graph = Graph()
    positions: dict[str, tuple[int, int]] = {}
    need, settings = ChatInput(_id="need"), AgenticRunSettingsComponent(_id="settings")
    if name == BUGFIX_FLOW:
        settings.set(work_type="bug_fix")
    for comp, pos in ((need, (0, 200)), (settings, (420, 200))):
        graph.add_component(comp)
        positions[comp._id] = pos
    graph.add_component_edge("need", ("message", "need"), "settings")

    def document_node(source: str, x_pos: int) -> None:  # the source's full document, readable on the canvas
        doc = AgenticDocumentComponent(_id=f"{source}_doc")
        graph.add_component(doc)
        positions[doc._id] = (x_pos, -380)
        graph.add_component_edge(source, ("document", "document"), doc._id)

    document_node("settings", 420)
    prev, prev_out, x = "settings", "run", 840
    for kind, nid, setting in PIPELINES[name]:
        if kind == "gate":
            gate = HumanInput(_id=nid)
            gate.set(decisions=list(PIPELINE_DECISIONS))
            gate.outputs = [Output(display_name=d, name=f"branch_{action_id(d)}", method="route_branch", group_outputs=True)
                            for d in PIPELINE_DECISIONS]
            gate.map_outputs()
            gate._set_output_types(list(gate.get_outputs_map().values()))
            gate.display_name = f"{setting} · {GATE_PROMPTS.get(setting, 'Approve?')}"
            graph.add_component(gate)
            positions[nid] = (x, 200)
            graph.add_component_edge(prev, (prev_out, "prompt"), nid)
            for i, label in enumerate(PIPELINE_DECISIONS[1:]):  # every choice except Approve ends in a Gate Outcome node
                outcome = action_id(label)
                oid = f"{nid}_{outcome}"
                node = AgenticGateOutcomeComponent(_id=oid)
                node.set(outcome=outcome)
                graph.add_component(node)
                positions[oid] = (x, 720 + i * 380)
                graph.add_component_edge(nid, (f"branch_{outcome}", "pack"), oid)
            prev, prev_out = nid, "branch_approve"
        elif kind == "prereqs":
            node = AgenticPrerequisitesComponent(_id=nid)
            graph.add_component(node)
            positions[nid] = (x, 200)
            graph.add_component_edge(prev, (prev_out, "pack"), nid)
            prev, prev_out = nid, "result"
        else:
            node = AgenticStageComponent(_id=nid) if kind == "stage" else AgenticPhaseComponent(_id=nid)
            node.set(**({"stage": setting} if kind == "stage" else {"phase": setting}))
            graph.add_component(node)
            positions[nid] = (x, 200)
            graph.add_component_edge(prev, (prev_out, "pack"), nid)
            document_node(nid, x)
            prev, prev_out = nid, "review" if kind == "stage" else "result"
        x += 420
    summary, out = AgenticRunSummaryComponent(_id="summary"), ChatOutput(_id="out")
    for comp, pos in ((summary, (x, 200)), (out, (x + 420, 200))):
        graph.add_component(comp)
        positions[comp._id] = pos
    graph.add_component_edge(prev, (prev_out, "pack"), "summary")
    graph.add_component_edge("summary", ("summary", "input_value"), "out")
    graph.prepare()
    dump = graph.dump(name=name, description=DESCRIPTIONS[name])
    for node in dump["data"]["nodes"]:
        px, py = positions.get(node["id"], (0, 0))
        node.update(type="genericNode", position={"x": px, "y": py})
    return editor_ready(dump)


def all_flows() -> dict[str, dict[str, Any]]:
    """Every platform flow, locked: the canvas opens read-only (unlock it in the flow's settings to change Run Settings).
    Running from the Playground or the API is not affected by the lock."""
    flows = {
        TASK_FLOW: task_flow(),
        STAGE_GATE_FLOW: gate_flow(STAGE_GATE_FLOW, STAGE_DECISIONS),
        BUDGET_GATE_FLOW: gate_flow(BUDGET_GATE_FLOW, BUDGET_DECISIONS),
        PIPELINE_FLOW: pipeline_flow(PIPELINE_FLOW),
        BUGFIX_FLOW: pipeline_flow(BUGFIX_FLOW),
    }
    return {name: {**dump, "locked": True} for name, dump in flows.items()}


# ---- flow files ----------------------------------------------------------------------------------
# workflows/langflow/<flow name>.json, generated from the code above. LANGFLOW_LOAD_FLOWS_PATH points Langflow at this folder,
# so it loads them when it starts; with LANGFLOW_LOAD_FLOWS_OVERWRITE_ON_NAME_MATCH=True a flow of the same name is replaced.

FLOW_FILES = Path(__file__).resolve().parents[2] / "workflows" / "langflow"


def flow_file_text(dump: dict[str, Any]) -> str:
    return json.dumps(dump, indent=2, ensure_ascii=False) + "\n"


def export_flows(folder: Path | None = None) -> dict[str, Path]:
    """Write every platform flow to <folder>/<flow name>.json; a file whose content is already current is left alone."""
    folder = folder or FLOW_FILES
    folder.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for name, dump in all_flows().items():
        path = folder / f"{name}.json"
        text = flow_file_text(dump)
        current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        if current != json.loads(text):
            path.write_bytes(text.encode("utf-8"))
        written[name] = path
    return written
