"""Flows the platform uploads to Langflow, built in code with lfx (as in the P1 spike).

task flow:  Chat Input (task input) -> LLM Agent (agent_id etc. set per job via tweaks) -> Chat Output (JSON)
gate flow:  Chat Input (review pack) -> Human Input (decisions) -> one Chat Output per decision
"""

from __future__ import annotations

from typing import Any

TASK_FLOW = "agentic-task"
STAGE_GATE_FLOW = "agentic-stage-gate"
BUDGET_GATE_FLOW = "agentic-budget-gate"
STAGE_DECISIONS = ("Approve", "Request Changes", "Reject")
BUDGET_DECISIONS = ("Raise Budget", "Stop")
AGENT_NODE = "agent"


def action_id(label: str) -> str:
    return label.strip().lower().replace(" ", "_")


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
    return graph.dump(name=TASK_FLOW, description="agentic-platform: one task through the LLM gateway")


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
    return graph.dump(name=name, description="agentic-platform: human approval gate")


def all_flows() -> dict[str, dict[str, Any]]:
    return {
        TASK_FLOW: task_flow(),
        STAGE_GATE_FLOW: gate_flow(STAGE_GATE_FLOW, STAGE_DECISIONS),
        BUDGET_GATE_FLOW: gate_flow(BUDGET_GATE_FLOW, BUDGET_DECISIONS),
    }
