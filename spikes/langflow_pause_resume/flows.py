"""Spike flows for P1: built with lfx in Python, dumped to Langflow JSON.

gate_flow:    ChatInput -> HumanInput (Approve / Request Changes / Reject) -> one ChatOutput per branch
slow_flow:    ChatInput -> SlowStep(5 s) -> ChatOutput                       (cross-run concurrency)
fanout_flow:  ChatInput -> SlowStep A (5 s) + SlowStep B (5 s) -> Join -> ChatOutput (in-run parallelism)
"""

from __future__ import annotations

import asyncio
import time

from lfx.components.flow_controls.human_input import HumanInput
from lfx.components.input_output import ChatInput, ChatOutput
from lfx.custom import Component
from lfx.graph import Graph
from lfx.io import MessageTextInput, Output
from lfx.schema.message import Message


class SlowStep(Component):
    display_name = "Slow Step"
    description = "Sleeps for a few seconds, then echoes its input with timing (spike only)."
    name = "SlowStep"

    inputs = [
        MessageTextInput(name="input_value", display_name="Input"),
        MessageTextInput(name="label", display_name="Label", value="step"),
        MessageTextInput(name="seconds", display_name="Seconds", value="5"),
    ]
    outputs = [Output(display_name="Output", name="output", method="run_step")]

    async def run_step(self) -> Message:
        started = time.time()
        await asyncio.sleep(float(self.seconds or 5))
        return Message(text=f"{self.label}: start={started:.2f} end={time.time():.2f} input={self.input_value}")


class JoinStep(Component):
    display_name = "Join"
    description = "Joins two inputs (spike only)."
    name = "JoinStep"

    inputs = [
        MessageTextInput(name="a", display_name="A"),
        MessageTextInput(name="b", display_name="B"),
    ]
    outputs = [Output(display_name="Output", name="output", method="join")]

    def join(self) -> Message:
        return Message(text=f"{self.a} | {self.b}")


def gate_flow() -> dict:
    need = ChatInput(_id="need")
    gate = HumanInput(_id="gate")
    labels = ["Approve", "Request Changes", "Reject"]
    gate.set(decisions=labels)
    # The GUI rebuilds one branch output per decision (update_outputs); do the same here.
    gate.outputs = [
        Output(display_name=lbl, name=f"branch_{lbl.lower().replace(' ', '_')}", method="route_branch", group_outputs=True)
        for lbl in labels
    ]
    gate.map_outputs()
    gate._set_output_types(list(gate.get_outputs_map().values()))
    outs = {k: ChatOutput(_id=f"out_{k}") for k in ("approve", "request_changes", "reject")}
    g = Graph()
    for c in (need, gate, *outs.values()):
        g.add_component(c)
    g.add_component_edge("need", ("message", "prompt"), "gate")
    for k, out in outs.items():
        g.add_component_edge("gate", (f"branch_{k}", "input_value"), out._id)
    g.prepare()
    return g.dump(name="spike-gate", description="P1 spike: HumanInput pause/resume")


def slow_flow() -> dict:
    need = ChatInput(_id="need")
    slow = SlowStep(_id="slow")
    out = ChatOutput(_id="out")
    g = Graph()
    for c in (need, slow, out):
        g.add_component(c)
    g.add_component_edge("need", ("message", "input_value"), "slow")
    g.add_component_edge("slow", ("output", "input_value"), "out")
    g.prepare()
    return g.dump(name="spike-slow", description="P1 spike: cross-run concurrency")


def fanout_flow() -> dict:
    need = ChatInput(_id="need")
    a = SlowStep(_id="slow_a")
    a.set(label="A")
    b = SlowStep(_id="slow_b")
    b.set(label="B")
    join = JoinStep(_id="join")
    out = ChatOutput(_id="out")
    g = Graph()
    for c in (need, a, b, join, out):
        g.add_component(c)
    g.add_component_edge("need", ("message", "input_value"), "slow_a")
    g.add_component_edge("need", ("message", "input_value"), "slow_b")
    g.add_component_edge("slow_a", ("output", "a"), "join")
    g.add_component_edge("slow_b", ("output", "b"), "join")
    g.add_component_edge("join", ("output", "input_value"), "out")
    g.prepare()
    return g.dump(name="spike-fanout", description="P1 spike: parallel branches in one run")
