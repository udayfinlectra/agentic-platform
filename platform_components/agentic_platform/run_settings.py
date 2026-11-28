"""Langflow node for the GUI agentic pipeline (logic in platform_core.gui_pipeline): AgenticRunSettingsComponent."""

from __future__ import annotations

from lfx.custom import Component
from lfx.io import DropdownInput, FloatInput, MessageTextInput, Output
from lfx.schema.message import Message

from platform_core.gui_pipeline import (
    DEFAULT_RUNS,
    lineage_table,
    overall_progress,
    pack_text,
    post,
    run_plan_table,
    store_for,
    usage_table,
)


class AgenticRunSettingsComponent(Component):
    display_name = "Run Settings"
    description = "Starts or continues an agentic run: the need, a Run ID, the work type and the target repository."
    icon = "settings"
    name = "AgenticRunSettings"

    inputs = [
        MessageTextInput(name="need", display_name="Need", info="What should be built or fixed (connect Chat Input)"),
        MessageTextInput(name="run_id", display_name="Run ID", value="",
                         info="Leave empty for a new run; use the same Run ID to continue after Request Changes or Stop"),
        DropdownInput(name="work_type", display_name="Work type", value="new_development",
                      options=["new_development", "enhancement", "bug_fix", "hot_fix"]),
        MessageTextInput(name="repo", display_name="Repository", value="",
                         info="Target repo, e.g. D:\\GIT\\leave-app (created for new development; needed from Build on)"),
        FloatInput(name="build_budget", display_name="Build budget (USD)", value=10.0),
        MessageTextInput(name="runs_dir", display_name="Runs folder", value=DEFAULT_RUNS, advanced=True),
    ]
    outputs = [Output(display_name="Run", name="run", method="start")]

    async def start(self) -> Message:
        from datetime import UTC, datetime

        from governance.git_naming import GitRules, topic_branch

        need = str(self.need or "").strip()
        if not need:
            raise ValueError("type the need in the chat (or the Need field)")
        run_id = str(self.run_id or "").strip() or datetime.now(UTC).strftime("run-%Y%m%d-%H%M%S")
        topic = topic_branch(GitRules.load(), self.work_type, need) if self.work_type not in ("bug_fix", "hot_fix") else ""
        run = {"run_id": run_id, "need": need, "work_type": self.work_type, "repo": str(self.repo or "").strip(),
               "build_budget": float(self.build_budget or 10.0), "runs_dir": str(self.runs_dir or DEFAULT_RUNS), "topic": topic}
        store = store_for(run)
        continuing = bool(store.load_state().get("run_settings"))
        store.update_state(run_settings=run)  # later nodes read the settings from here
        kind = "bugfix" if self.work_type in ("bug_fix", "hot_fix") else "delivery"
        text = (f"{'Continuing' if continuing else 'Starting'} run **{run_id}** ({self.work_type}). Run folder: {store.path}"
                + (f" · repository {run['repo']}" if run["repo"] else "")
                + f"\n\n{overall_progress(store, kind)}\n\n{run_plan_table(store, kind)}")
        if continuing:
            text += f"\n\n{lineage_table(store)}\n\n{usage_table(store, kind)}"
        await post(self, "Run Settings", text)
        self.status = f"run {run_id} · {self.work_type} · {store.path}"
        return Message(text=pack_text({"run": run}))
