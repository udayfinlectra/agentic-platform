"""Langflow node for the GUI agentic pipeline (logic in platform_core.gui_pipeline): AgenticRunSummaryComponent."""

from __future__ import annotations

from lfx.custom import Component
from lfx.io import MessageTextInput, Output
from lfx.schema.message import Message

from platform_core.gui_pipeline import (
    lineage_table,
    overall_progress,
    read_pack,
    record_previous,
    run_plan_table,
    store_for,
    usage_table,
)


class AgenticRunSummaryComponent(Component):
    display_name = "Run Summary"
    description = "Final summary of the run: progress, the run plan, the lineage of approved outputs, where the documents are."
    icon = "file-text"
    name = "AgenticRunSummary"

    inputs = [MessageTextInput(name="pack", display_name="Input")]
    outputs = [Output(display_name="Summary", name="summary", method="run")]

    def run(self) -> Message:
        pack = read_pack(str(self.pack))
        graph = getattr(self, "graph", None)
        record_previous(pack, graph)
        store = store_for(pack["run"])
        state = store.load_state()
        kind = "bugfix" if state.get("work_type") in ("bug_fix", "hot_fix") else "delivery"
        docs = sorted(p.name for p in (store.path / "docs").glob("*.md")) if (store.path / "docs").exists() else []
        from platform_core.gui_pipeline import output_map, read_ledger, usage_of

        spent = usage_of(read_ledger(store.path.parent, store.run_id))["cost"]  # every phase included, failed attempts too
        text = (f"**Run {store.run_id}** ({state.get('work_type')}) finished at {pack.get('stage')}. Spent ${spent:.2f}.\n\n"
                f"{overall_progress(store, kind)}\n\n{run_plan_table(store, kind)}\n\n{lineage_table(store)}\n\n"
                f"{usage_table(store, kind)}\n\n"
                f"{output_map(store)}\n\n"
                f"- Topic branch: {state.get('topic_branch') or '-'}\n- Documents in {store.path / 'docs'}: {', '.join(docs) or '-'}")
        self.status = text
        return Message(text=text)
