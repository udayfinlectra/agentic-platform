"""Langflow node for the GUI agentic pipeline (logic in platform_core.gui_pipeline): AgenticGateOutcomeComponent."""

from __future__ import annotations

from lfx.custom import Component
from lfx.io import DropdownInput, MessageTextInput, Output
from lfx.schema.message import Message

from platform_core.gui_pipeline import (
    OUTCOMES,
    post,
    read_pack,
    record_outcome,
    start_run,
)

TITLE = {"request_changes": "Changes requested", "rerun": "Rerun", "restart": "Restart", "stop": "Stopped", "reject": "Rejected"}


class AgenticGateOutcomeComponent(Component):
    display_name = "Gate Outcome"
    description = ("What a gate's other choices do: Request Changes (rework on the next run), Rerun (rework now), Restart (new run "
                   "from S1), Stop (review again later), Reject.")
    icon = "flag"
    name = "AgenticGateOutcome"

    inputs = [
        MessageTextInput(name="pack", display_name="Input", info="From one of a gate's branches other than Approve"),
        DropdownInput(name="outcome", display_name="Outcome", value="request_changes", options=list(OUTCOMES)),
    ]
    outputs = [Output(display_name="Message", name="message", method="run")]

    async def run(self) -> Message:
        graph = getattr(self, "graph", None)
        text, start = record_outcome(read_pack(str(self.pack)), self.outcome, graph)
        if start is not None:
            try:
                job = await start_run(start, getattr(graph, "flow_id", ""), str(getattr(graph, "session_id", "") or start["run_id"]))
                text += f" New run started (job {job[:8]}); its steps appear below."
            except Exception as exc:  # noqa: BLE001 - say what to do instead of failing silently
                text += f" Could not start it automatically ({exc}); run the flow again with Run ID {start['run_id']}."
        self.status = text
        await post(self, TITLE.get(self.outcome, self.outcome), text)
        return Message(text=text)
