"""Langflow node for the GUI agentic pipeline: AgenticPrerequisitesComponent (blueprint stage P).

Checks what the run needs (config/prerequisites.yaml). Run Settings -> Prerequisites setup decides what happens:
  Check only     report what is there and what is missing
  Auto install   install what is missing (winget, PyPI into a tools venv, Docker images), then check again
  Manual steps   the exact PowerShell commands, step by step
Secrets, accounts and anything needing administrator rights or a restart are never automated. The run stops here only when
something the design stages need is missing; what later phases need is listed for later.
"""

from __future__ import annotations

import asyncio

from lfx.custom import Component
from lfx.io import MessageTextInput, Output
from lfx.schema.message import Message

from platform_core.gui_pipeline import pack_text, post, read_pack, store_for
from platform_core.prereqs import Prereqs, Result, blocking, catalog, in_scope, markdown


class AgenticPrerequisitesComponent(Component):
    display_name = "Prerequisites"
    description = "Stage P: checks what the run needs; installs it (Auto install) or gives the PowerShell steps (Manual steps)."
    icon = "list-checks"
    name = "AgenticPrerequisites"

    inputs = [MessageTextInput(name="pack", display_name="Input", info="From Run Settings")]
    outputs = [Output(display_name="Run", name="result", method="run")]

    async def run(self) -> Message:
        pack = read_pack(str(self.pack))
        run = pack["run"]
        mode = run.get("prereq_mode", "check")
        pre = Prereqs()
        items = in_scope(catalog(), "all")
        results = await asyncio.to_thread(pre.report, "all", items)
        missing = [r for r in results if r.status != "ok"]
        await post(self, "Prerequisites", f"Prerequisites ({mode}): {len(results) - len(missing)} of {len(results)} in place"
                                          + (f"; missing: {', '.join(r.label for r in missing)}" if missing else "."))
        if mode == "auto" and missing:
            by_key = {i.key: i for i in items}
            await post(self, "Prerequisites", "Auto install: installing from winget, PyPI and Docker Hub (accepting the package "
                                              "licence terms on your behalf). Secrets, accounts and administrator steps stay manual.")
            done = []
            for r in results:
                if r.status == "ok":
                    done.append(r)
                    continue
                self.status = f"installing {r.label}..."
                if r.automatable:
                    await post(self, "Prerequisites", f"Installing {r.label}...")
                status, detail = await asyncio.to_thread(pre.install, by_key[r.key])
                if status == "installed":
                    ok, check_detail = await asyncio.to_thread(pre.check, by_key[r.key])
                    if not ok:
                        status, detail = "failed", f"{detail}; still not found: {check_detail}"
                done.append(Result(r.key, r.label, r.phase, r.required, status, detail, [] if status == "installed" else r.steps,
                                   r.automatable))
                if r.automatable:
                    await post(self, "Prerequisites", f"{r.label}: {status} ({detail})")
            results = done
        report = markdown(results, mode)
        await post(self, "Prerequisites report", report)
        docs = store_for(run).path / "docs"
        docs.mkdir(parents=True, exist_ok=True)
        (docs / "prerequisites.md").write_text(report, encoding="utf-8")  # shown on the Inbox outputs page
        stop = blocking(results, "design")
        if stop:
            self.status = "missing: " + ", ".join(r.label for r in stop)
            raise ValueError("The design stages cannot start: " + "; ".join(f"{r.label} ({r.detail})" for r in stop)
                             + ". Follow the steps in the Prerequisites report, then run the flow again with the same Run ID.")
        later = [r.label for r in blocking(results, "all")]
        self.status = "ready" + (f"; needed later: {', '.join(later)}" if later else "")
        return Message(text=pack_text({"run": run}))
