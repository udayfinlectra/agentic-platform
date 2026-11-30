"""Langflow node for the GUI agentic pipeline (logic in platform_core.gui_pipeline): AgenticRunSettingsComponent.

The application type, domain and stack choices (UI framework, styling, backend, API, database, cache, sign-in, integrations,
tests, runtime) are built from patterns/stack_options.yaml: a dropdown per single-choice group, a multi-select per checkbox group.
Picking the application type shows only the groups and options for it (when: {app_type: [...]} in the file).
"Repository layout" (patterns/layouts/, platform_core.layout) is resolved when the run starts and kept in
runs/<id>/overrides/layout.yaml; a continuing run keeps the one it started with. A layout with git.topic (modular-monorepo:
agent/<run-id>) names the topic branch. "Logo and brand" and its location are kept from the start of the run as well.
"""

from __future__ import annotations

from pathlib import Path

from lfx.custom import Component
from lfx.io import DropdownInput, FloatInput, MessageTextInput, MultiselectInput, Output
from lfx.schema.message import Message

from platform_core.gui_pipeline import (
    DEFAULT_RUNS,
    inbox_url,
    lineage_table,
    overall_progress,
    pack_text,
    post,
    run_plan_table,
    store_for,
    target_repo,
    usage_table,
)
from platform_core.layout import AUTO as LAYOUT_AUTO
from platform_core.layout import choices as layout_choices
from platform_core.overrides import APP_TYPE, app_type_of, apply_choices, offered, options, visible

BRAND_MODES = {"None": "none", "Auto: generate 4 concepts to choose from": "auto", "Manual: use my logo files": "manual"}
BRAND_LABELS = {value: label for label, value in BRAND_MODES.items()}
PREREQ_MODES = {"Check only": "check", "Auto install": "auto", "Manual steps": "manual"}
LAYOUTS = {label: value for value, label in layout_choices()}  # Repository layout dropdown: label -> profile (Auto first)


def layout_value(picked: str | None) -> str:
    """The profile behind a Repository layout label (a profile name typed or sent as a tweak works too); else Auto."""
    picked = str(picked or "").strip()
    return LAYOUTS.get(picked) or (picked if picked in LAYOUTS.values() else LAYOUT_AUTO)


def _label(opt: dict) -> str:
    return opt["label"] + (" (experimental)" if opt.get("support") == "experimental" else "")


def _other_label(group: dict) -> str:
    return next(_label(o) for o in group["options"] if o["key"] == "other")


def _default_value(group: dict, app: str):
    """The default label(s) of a group among the options shown for this application type."""
    shown = offered(group, app)
    default = group.get("default")
    if group["type"] == "radio":
        return next((_label(o) for o in shown if o["key"] == default), _label(shown[0]))
    return [_label(o) for o in shown if o["key"] in (default or [])]


def _choice_inputs() -> list:
    """A dropdown (one choice) or multi-select (several) per group, each followed by a 'describe' text box that is shown only
    when "Other (describe)" is picked (update_build_config). Groups for another application type start hidden."""
    inputs = []
    groups = options()["groups"]
    app = app_type_of({}, groups)  # the default application type
    for group in groups:
        labels = [_label(o) for o in offered(group, app)]
        shown = visible(group, app)
        value = _default_value(group, app)
        if group["type"] == "radio":
            inputs.append(DropdownInput(name=f"stack_{group['key']}", display_name=group["label"], options=labels, value=value,
                                        real_time_refresh=True, show=shown,
                                        info=group.get("note") or "Applied when the run starts; change it later at G-STACK in the Approval Inbox"))
        else:
            inputs.append(MultiselectInput(name=f"stack_{group['key']}", display_name=group["label"], options=labels, value=value,
                                           real_time_refresh=True, show=shown, info="Pick any; applied when the run starts",
                                           advanced=False))
        inputs.append(MessageTextInput(name=f"stack_{group['key']}_other", display_name=f"{group['label']}: describe 'Other'",
                                       value="", show=False, info="Shown when 'Other (describe)' is picked above"))
    return inputs


class AgenticRunSettingsComponent(Component):
    display_name = "Run Settings"
    description = ("Starts or continues an agentic run: the need, a Run ID, the work type, the target repository and its folder "
                   "layout, the business domain and compliance, and the stack (UI, backend, API, database, sign-in, integrations, "
                   "tests).")
    icon = "settings"
    name = "AgenticRunSettings"

    inputs = [
        MessageTextInput(name="need", display_name="Need", info="What should be built or fixed (connect Chat Input)"),
        MessageTextInput(name="run_id", display_name="Run ID", value="",
                         info="Leave empty for a new run; use the same Run ID to continue after Request Changes or Stop"),
        DropdownInput(name="work_type", display_name="Work type", value="new_development",
                      options=["new_development", "enhancement", "bug_fix", "hot_fix"]),
        MessageTextInput(name="repo", display_name="Repository", value="",
                         info="Target repo, e.g. D:\\GIT\\leave-app (created for new development). Empty for new development: "
                              "runs\\<run-id>\\app. Enhancements and fixes need the existing product's folder."),
        DropdownInput(name="repo_layout", display_name="Repository layout", options=list(LAYOUTS),
                      value=next(label for label, value in LAYOUTS.items() if value == LAYOUT_AUTO),
                      info="Where code, tests, packaging and documents go in the repository (patterns/layouts/). Auto: the "
                           "repository's .agentic/layout.yaml, else detected from its folders (modules/*/src/ and apps/api/src/: "
                           "modular monorepo), else the platform default. The repository's own file always wins; a "
                           "continuing run keeps the layout it started with."),
        DropdownInput(name="brand_mode", display_name="Logo and brand", options=list(BRAND_MODES), value="None",
                      info="Auto: the brand designer makes 4 logo and brand concepts (SVG logo, favicon, colors, fonts) and you "
                           "choose one on the run page before G-BRAND. Manual: your own logo files (location below, or on the "
                           "run page). Either way the files are committed to the repository's brand folder."),
        MessageTextInput(name="brand_location", display_name="Brand files location", value="",
                         info="Manual only: a folder (or one file) with your logo, icons, fonts or brand guide; it can also be "
                              "entered on the run page at G-BRAND."),
        FloatInput(name="build_budget", display_name="Build budget (USD)", value=10.0),
        DropdownInput(name="prereq_mode", display_name="Prerequisites setup", value="Check only",
                      options=list(PREREQ_MODES),
                      info="Check only: report. Auto install: install what is missing (winget, PyPI, Docker images; secrets, "
                           "accounts and administrator steps stay manual). Manual steps: the PowerShell commands to run."),
        *_choice_inputs(),
        MessageTextInput(name="runs_dir", display_name="Runs folder", value="", advanced=True,
                         info="Empty: the runs folder in the platform repository"),
    ]
    outputs = [Output(display_name="Run", name="run", method="start", group_outputs=True),
               Output(display_name="Document", name="document", method="document_text", group_outputs=True)]

    def document_text(self) -> Message:
        """The run plan and where the application's outputs will be (shown by the Document node above this one)."""
        from platform_core.gui_pipeline import output_map

        run_id = getattr(self, "_started_run_id", "") or str(self.run_id or "").strip()
        if not run_id:
            return Message(text="Start the run to see its plan and where its outputs go.")
        store = store_for({"run_id": run_id, "runs_dir": str(self.runs_dir or DEFAULT_RUNS), "need": str(self.need or ""),
                           "work_type": self.work_type})
        kind = "bugfix" if self.work_type in ("bug_fix", "hot_fix") else "delivery"
        return Message(text=f"# Run {run_id}\n\n{run_plan_table(store, kind)}\n\n{output_map(store)}")

    def update_build_config(self, build_config, field_value, field_name=None):
        """Show a group's 'describe' text box only while "Other (describe)" is picked in it; when the application type changes,
        show only the groups and options for that type (a choice that does not exist for it goes back to the default)."""
        if not field_name or not field_name.startswith("stack_") or field_name.endswith("_other"):
            return build_config
        groups = options()["groups"]
        group = next((g for g in groups if f"stack_{g['key']}" == field_name), None)
        if group is None:
            return build_config
        picked = field_value if isinstance(field_value, list) else [field_value]
        if f"{field_name}_other" in build_config:
            build_config[f"{field_name}_other"]["show"] = _other_label(group) in picked
        if group["key"] == APP_TYPE:
            by_label = {_label(o): o["key"] for o in group["options"]}
            app = app_type_of({APP_TYPE: by_label.get(field_value)}, groups)
            for g in groups:
                name = f"stack_{g['key']}"
                if g["key"] == APP_TYPE or name not in build_config:
                    continue
                field = build_config[name]
                shown = visible(g, app)
                labels = [_label(o) for o in offered(g, app)]
                field["show"] = shown
                field["options"] = labels
                current = field.get("value")
                if g["type"] == "radio" and current not in labels:
                    field["value"] = _default_value(g, app)
                elif g["type"] == "checkbox":
                    field["value"] = [v for v in (current or []) if v in labels]
                if f"{name}_other" in build_config:
                    value = field["value"] if isinstance(field["value"], list) else [field["value"]]
                    build_config[f"{name}_other"]["show"] = shown and _other_label(g) in value
        return build_config

    def _choices(self) -> dict:
        chosen: dict = {"other": {}}
        groups = options()["groups"]
        app_group = next((g for g in groups if g["key"] == APP_TYPE), None)
        app_labels = {_label(o): o["key"] for o in app_group["options"]} if app_group else {}
        app = app_type_of({APP_TYPE: app_labels.get(getattr(self, f"stack_{APP_TYPE}", None))}, groups)
        for group in groups:
            if not visible(group, app):
                continue  # not for this application type
            by_label = {_label(o): o["key"] for o in offered(group, app)}
            value = getattr(self, f"stack_{group['key']}", None)
            if group["type"] == "radio":
                chosen[group["key"]] = by_label.get(value, group.get("default"))
            else:
                chosen[group["key"]] = [by_label[v] for v in (value or []) if v in by_label]
            picked = chosen[group["key"]] if isinstance(chosen[group["key"]], list) else [chosen[group["key"]]]
            if "other" in picked:
                chosen["other"][group["key"]] = str(getattr(self, f"stack_{group['key']}_other", "") or "")
        return chosen

    async def start(self) -> Message:
        from datetime import UTC, datetime

        from governance.git_naming import GitRules, for_layout, topic_branch

        need = str(self.need or "").strip()
        if not need:
            raise ValueError("type the need in the chat (or the Need field)")
        run_id = str(self.run_id or "").strip() or datetime.now(UTC).strftime("run-%Y%m%d-%H%M%S")
        run = {"run_id": run_id, "need": need, "work_type": self.work_type, "repo": str(self.repo or "").strip(),
               "build_budget": float(self.build_budget or 10.0), "runs_dir": str(self.runs_dir or DEFAULT_RUNS), "topic": "",
               "prereq_mode": PREREQ_MODES.get(getattr(self, "prereq_mode", "Check only"), "check"),
               "brand_mode": BRAND_MODES.get(str(getattr(self, "brand_mode", "None") or "None"), "none"),
               "brand_location": str(getattr(self, "brand_location", "") or "").strip()}
        try:
            run["flow_id"] = str(self.flow_id or "")  # the outputs page opens this flow beside the outputs
        except AttributeError:  # not running inside a Langflow graph (tests)
            run["flow_id"] = ""
        if not run["repo"] and not (Path(run["runs_dir"]) / run_id).exists():  # a new run: check before any folder or spending
            target_repo(run)  # raises for enhancements and fixes, which change an existing product
        store = store_for(run)
        self._started_run_id = run_id  # the Document output shows this run
        previous = store.load_state().get("run_settings") or {}
        continuing = bool(previous)
        typed = run["repo"]
        run["repo"] = target_repo(run, previous)  # empty: the repository this run already used, else a new folder (default_repo)
        from platform_core import layout as layouts

        choice = layout_value(getattr(self, "repo_layout", None))  # missing in flows saved before the field: Auto
        layout, layout_source = layouts.start_run(store, choice, run["repo"])  # a continuing run keeps its own
        run["repo_layout"] = (previous.get("repo_layout") if continuing else None) or choice  # the choice the layout came from
        rules = for_layout(GitRules.load(), layout, run_id)  # the layout's git.topic (agent/<run-id>) names the branch, else config/git.yaml
        if rules.topic or self.work_type not in ("bug_fix", "hot_fix"):
            run["topic"] = topic_branch(rules, self.work_type, need)
        brand_kept = continuing and "brand_mode" in previous  # like the layout, Logo and brand is fixed for the run
        if brand_kept:
            run["brand_mode"], run["brand_location"] = previous.get("brand_mode") or "none", previous.get("brand_location") or ""
        from platform_core.run_control import clear_stop

        clear_stop(store)  # starting or continuing the run lifts an earlier Stop
        job = str(getattr(getattr(self, "graph", None), "run_id", "") or "")
        store.update_state(run_settings=run, **({"langflow_job": job} if job else {}))  # later nodes read the settings here
        kind = "bugfix" if self.work_type in ("bug_fix", "hot_fix") else "delivery"
        if continuing:
            stack_note = "Domain and stack: kept as chosen or edited at G-STACK (change them in the Approval Inbox -> Stack & skills)."
        else:
            applied = apply_choices(store, self._choices(), reviewer="run settings")
            stack_note = "Domain and stack: " + "; ".join(applied["picked"])
            if applied["experimental"]:
                stack_note += ("\n\n**Experimental choices**: " + "; ".join(applied["experimental"])
                               + ". The agents are instructed for them, but some automated checks or the test run may not cover them yet.")
        from platform_core.gui_pipeline import output_map

        text = (f"{'Continuing' if continuing else 'Starting'} run **{run_id}** ({self.work_type}). Run folder: {store.path}"
                + f" · repository {run['repo']}"
                + ("" if typed else " (Repository was empty: " + ("kept from this run" if previous.get("repo") else
                                                                   "a new folder for this run") + ")")
                + f"\n\nRepository layout{' (kept from the start of this run)' if continuing else ''}: "
                  f"{layouts.summary(layout, layout_source)}"
                + f"\n\nLogo and brand{' (kept from the start of this run; use a new Run ID to change it)' if brand_kept else ''}: "
                  f"{BRAND_LABELS.get(run['brand_mode'], run['brand_mode'])}"
                + (f" · files: {run['brand_location']}" if run["brand_mode"] == "manual" and run["brand_location"] else "")
                + f"\n\n**Run page** (Langflow with a side bar: outputs with diagrams drawn, approvals, live messages; "
                  f"Stop / Resume / Start fresh): "
                  f"{inbox_url()}/outputs?run={run_id}"
                + f"\n\n{stack_note}\n\n{overall_progress(store, kind)}\n\n{run_plan_table(store, kind)}\n\n{output_map(store)}")
        if continuing:
            text += f"\n\n{lineage_table(store)}\n\n{usage_table(store, kind)}"
        await post(self, "Run Settings", text)
        self.status = f"run {run_id} · {self.work_type} · {store.path}"
        return Message(text=pack_text({"run": run}))
