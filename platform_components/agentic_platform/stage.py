"""Langflow node for the GUI agentic pipeline (logic in platform_core.gui_pipeline): AgenticStageComponent."""

from __future__ import annotations

from lfx.custom import Component
from lfx.io import DropdownInput, MessageTextInput, Output
from lfx.schema.message import Message

from platform_core.gui_pipeline import (
    STAGES,
    TITLES,
    auto_approve,
    bar,
    has,
    inbox_url,
    lineage_table,
    overall_progress,
    pack_text,
    post,
    read_pack,
    record_previous,
    resume_paused,
    run_stage,
    skip_reason,
    store_for,
)


class AgenticStageComponent(Component):
    display_name = "Agentic Stage"
    description = "Runs one stage (its agents and automated checks), shows its output in the Playground and hands the review to its gate."
    icon = "workflow"
    name = "AgenticStage"

    inputs = [
        MessageTextInput(name="pack", display_name="Input", info="From Run Settings or a gate's Approve branch"),
        DropdownInput(name="stage", display_name="Stage", value="S2", options=list(STAGES)),
    ]
    outputs = [Output(display_name="Review", name="review", method="run", group_outputs=True),
               Output(display_name="Document", name="document", method="document_text", group_outputs=True)]

    def document_text(self) -> Message:
        """The stage's full document and where the outputs are (shown by the Document node above this one)."""
        from platform_core.gui_pipeline import stage_document

        return Message(text=stage_document(self.stage, store_for(read_pack(str(self.pack))["run"])))

    async def run(self) -> Message:
        pack = read_pack(str(self.pack))
        graph = getattr(self, "graph", None)
        prev = pack.get("stage")
        record_previous(pack, graph)
        run, store = pack["run"], store_for(pack["run"])
        if prev and not pack.get("skipped"):
            await post(self, "Lineage", lineage_table(store))
        gate, node, done = STAGES[self.stage]
        title = f"{self.stage} {TITLES.get(self.stage, '')}".strip()
        from platform_core.run_control import stop_reason

        stopped = stop_reason(store)
        if stopped and not has(store, done):
            await post(self, title, f"{title}: not started, the run was {stopped}. Resume continues from here (run page, "
                                    f"or run the flow again with Run ID {run['run_id']}).")
            self.status = f"{title}: {stopped}"
            self.stop("review")
            return Message(text=pack_text({"run": run, "stage": self.stage, "gate": gate, "skipped": True,
                                           "summary": f"{self.stage} not started: {stopped}"}))
        resumed = resume_paused(store, self.stage)
        if resumed:
            await post(self, title, f"{title}: stopped earlier at {gate}; showing the same review again (not redone).")
            self.status = f"{gate}: review again after Stop"
            return Message(text=pack_text({"run": run, **resumed}))
        skipped = skip_reason(store, self.stage, run)
        if skipped:
            auto_approve(graph, node)
            self.status = skipped
            await post(self, title, f"{title}: {skipped}; passing through.")
            return Message(text=pack_text({"run": run, "stage": self.stage, "gate": gate, "skipped": True, "summary": skipped}))
        if has(store, done) and not store.load_state().get("feedback", {}).get(self.stage):
            auto_approve(graph, node)
            self.status = f"{gate} already approved: passing through"
            await post(self, title, f"{title}: already approved at {gate} in this run, passing through.")
            return Message(text=pack_text({"run": run, "stage": self.stage, "gate": gate, "skipped": True,
                                           "summary": f"{self.stage} already approved at {gate}"}))
        kind = "bugfix" if run.get("work_type") in ("bug_fix", "hot_fix") else "delivery"
        await post(self, title, f"{title}: running (agents and automated checks)...\n\n{overall_progress(store, kind, self.stage)}")

        async def progress(line: str) -> None:
            self.status = line
            await post(self, f"{title} progress", line)

        out = await run_stage(self.stage, run, on_progress=progress)
        link = f"\n\n[Full output with diagrams]({inbox_url()}/outputs?run={run['run_id']}#{self.stage})"
        await post(self, f"{title} result", f"{title} {bar(1, 1)} · done, waiting at {gate}\n\n" + out.pop("report", out["summary"]) + link,
                   usage=out.get("usage"))
        self.status = out["summary"][:300]
        return Message(text=pack_text(out))
