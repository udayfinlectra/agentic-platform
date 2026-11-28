"""Langflow node for the GUI agentic pipeline (logic in platform_core.gui_pipeline): AgenticRunSettingsComponent.

The stack choices (UI framework, styling, backend, API, database, cache, sign-in, integrations, tests, runtime) are built from
patterns/stack_options.yaml: a dropdown per single-choice group, a multi-select per checkbox group.
"""

from __future__ import annotations

from lfx.custom import Component
from lfx.io import DropdownInput, FloatInput, MessageTextInput, MultiselectInput, Output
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
from platform_core.overrides import apply_choices, options


def _label(opt: dict) -> str:
    return opt["label"] + (" (experimental)" if opt.get("support") == "experimental" else "")


def _choice_inputs() -> list:
    inputs = []
    for group in options()["groups"]:
        labels = [_label(o) for o in group["options"]]
        default = group.get("default")
        if group["type"] == "radio":
            value = next((_label(o) for o in group["options"] if o["key"] == default), labels[0])
            inputs.append(DropdownInput(name=f"stack_{group['key']}", display_name=group["label"], options=labels, value=value,
                                        info="Applied when the run starts; change it later at G-STACK in the Approval Inbox"))
        else:
            value = [_label(o) for o in group["options"] if o["key"] in (default or [])]
            inputs.append(MultiselectInput(name=f"stack_{group['key']}", display_name=group["label"], options=labels, value=value,
                                           info="Pick any; applied when the run starts", advanced=False))
    return inputs


class AgenticRunSettingsComponent(Component):
    display_name = "Run Settings"
    description = ("Starts or continues an agentic run: the need, a Run ID, the work type, the target repository, and the stack "
                   "(UI, backend, API, database, sign-in, integrations, tests).")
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
        *_choice_inputs(),
        MessageTextInput(name="runs_dir", display_name="Runs folder", value=DEFAULT_RUNS, advanced=True),
    ]
    outputs = [Output(display_name="Run", name="run", method="start")]

    def _choices(self) -> dict:
        chosen = {}
        for group in options()["groups"]:
            by_label = {_label(o): o["key"] for o in group["options"]}
            value = getattr(self, f"stack_{group['key']}", None)
            if group["type"] == "radio":
                chosen[group["key"]] = by_label.get(value, group.get("default"))
            else:
                chosen[group["key"]] = [by_label[v] for v in (value or []) if v in by_label]
        return chosen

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
        if continuing:
            stack_note = "Stack: kept as chosen or edited at G-STACK (change it in the Approval Inbox -> Stack & skills)."
        else:
            applied = apply_choices(store, self._choices(), reviewer="run settings")
            stack_note = "Stack: " + "; ".join(applied["picked"])
            if applied["experimental"]:
                stack_note += ("\n\n**Experimental choices**: " + "; ".join(applied["experimental"])
                               + ". The agents are instructed for them, but some automated checks or the test run may not cover them yet.")
        text = (f"{'Continuing' if continuing else 'Starting'} run **{run_id}** ({self.work_type}). Run folder: {store.path}"
                + (f" · repository {run['repo']}" if run["repo"] else "")
                + f"\n\n{stack_note}\n\n{overall_progress(store, kind)}\n\n{run_plan_table(store, kind)}")
        if continuing:
            text += f"\n\n{lineage_table(store)}\n\n{usage_table(store, kind)}"
        await post(self, "Run Settings", text)
        self.status = f"run {run_id} · {self.work_type} · {store.path}"
        return Message(text=pack_text({"run": run}))
