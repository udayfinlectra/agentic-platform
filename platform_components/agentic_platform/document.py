"""Langflow node for the GUI agentic pipeline: AgenticDocumentComponent.

One sits above every stage and phase on the canvas. It receives that node's full document (the same text as the Playground,
plus where the application's outputs are), so the document can be read inside the flow page: click the 🔍 next to this
node's output, or select the node to open Langflow's inspection panel. Langflow only computes an output that is connected,
which is why the document goes through this node instead of a loose output.
"""

from __future__ import annotations

from lfx.custom import Component
from lfx.io import MessageTextInput, Output
from lfx.schema.message import Message


class AgenticDocumentComponent(Component):
    display_name = "Document"
    description = "The stage's full document and where the application's outputs are: inspect this node's output to read it."
    icon = "file-text"
    name = "AgenticDocument"

    inputs = [MessageTextInput(name="document", display_name="Document", info="From a stage or phase node's Document output")]
    outputs = [Output(display_name="Document", name="document_out", method="show")]

    def show(self) -> Message:
        text = str(self.document or "")
        first = next((line.strip("# ").strip() for line in text.splitlines() if line.strip()), "Document")
        self.status = first[:120]
        return Message(text=text)
