"""Langflow node for the GUI agentic pipeline (logic in platform_core.gui_pipeline): AgenticPhaseComponent."""

from __future__ import annotations

from lfx.custom import Component
from lfx.io import DropdownInput, MessageTextInput, Output
from lfx.schema.message import Message

from platform_core.gui_pipeline import (
    PHASES,
    TITLES,
    auto_approve,
    inbox_url,
    overall_progress,
    pack_text,
    phase_usage,
    post,
    read_pack,
    record_previous,
    run_phase,
    store_for,
    target_repo,
)


class AgenticPhaseComponent(Component):
    display_name = "Agentic Phase"
    description = "Runs a whole phase (build, deliver or release). Its own stage gates wait in the Approval Inbox (127.0.0.1:7870)."
    icon = "layers"
    name = "AgenticPhase"

    inputs = [
        MessageTextInput(name="pack", display_name="Input", info="From the previous gate's Approve branch"),
        DropdownInput(name="phase", display_name="Phase", value="build", options=list(PHASES)),
    ]
    outputs = [Output(display_name="Result", name="result", method="run", group_outputs=True),
               Output(display_name="Document", name="document", method="document_text", group_outputs=True)]

    def document_text(self) -> Message:
        """The phase's status and where the application's outputs are (shown by the Document node above this one)."""
        from platform_core.gui_pipeline import stage_document

        return Message(text=stage_document(self.phase, store_for(read_pack(str(self.pack))["run"])))

    async def run(self) -> Message:
        pack = read_pack(str(self.pack))
        graph = getattr(self, "graph", None)
        record_previous(pack, graph)
        run, store = pack["run"], store_for(pack["run"])
        gate, node, done = PHASES[self.phase]
        title = TITLES.get(self.phase, self.phase)
        if store.load_state().get(done):
            if node:
                auto_approve(graph, node)
            self.status = f"{self.phase} already done: passing through"
            await post(self, title, f"{title}: already done in this run, passing through.")
            return Message(text=pack_text({"run": run, "stage": self.phase, "gate": gate, "skipped": True,
                                           "summary": f"{self.phase} already done"}))
        from datetime import UTC, datetime

        from platform_core.run_control import stop_reason

        stopped = stop_reason(store)
        if stopped:
            await post(self, title, f"{title}: not started, the run was {stopped}. Resume continues from here.")
            self.status = f"{self.phase}: {stopped}"
            self.stop("result")
            return Message(text=pack_text({"run": run, "stage": self.phase, "gate": gate, "skipped": True,
                                           "summary": f"{self.phase} not started: {stopped}"}))
        kind = "bugfix" if run.get("work_type") in ("bug_fix", "hot_fix") else "delivery"
        started = datetime.now(UTC).isoformat()
        self.status = f"{self.phase} running; answer its gates in the Approval Inbox"
        repo = target_repo(run, store.load_state().get("run_settings"))  # raises at once when a fix has no repository
        page = f"{inbox_url()}/outputs?run={run['run_id']}&tab=approvals"
        await post(self, title, f"{title}: running in {repo}. Its stage gates are announced here as they open and decided in "
                                f"the run page's Approvals tab: {page} (or the Approval Inbox {inbox_url()}; start it with "
                                f"`python -m platform_core.inbox` if it is not running).\n\n{overall_progress(store, kind, self.phase)}")

        async def say(gate_title: str, text: str) -> None:  # the phase's gates (G-BE, G-REVIEW, E1, ...) in this chat
            await post(self, gate_title, text)

        out = await run_phase(self.phase, run, on_gate=say)
        used = phase_usage(store, self.phase, since=started)  # the whole phase, also after a resume
        if out.get("stopped"):
            await post(self, f"{title} stopped", f"{out['summary']}\n\nTokens and cost until the stop: {used}\n\n"
                                                 f"{overall_progress(store, kind)}")
            self.status = out["summary"][:300]
            self.stop("result")  # nothing after this node runs; the run waits for Resume
            return Message(text=pack_text(out))
        await post(self, f"{title} result", f"{out['summary']}\n\nTokens and cost of this phase: {used}\n\n{overall_progress(store, kind)}")
        self.status = out["summary"]
        return Message(text=pack_text(out))
