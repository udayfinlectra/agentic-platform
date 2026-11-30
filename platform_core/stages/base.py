"""Shared plumbing for stages: call one agent with one mapped skill and check its output contract."""

from __future__ import annotations

from typing import Any

from governance.contracts import check_contract

from ..skills import SkillCatalog
from .callers import AgentCaller


class StageFailed(RuntimeError):
    """Retries used up (E2)."""

    retry = True  # the scheduler may run the task again (with this error as feedback)


def failed_with(message: str, outputs: dict[str, Any], cost_usd: float = 0.0) -> StageFailed:
    """StageFailed that keeps the last attempt's output (artifact name -> data), so the person can fix it by hand on the run
    page ("Fix and retry") instead of asking the agents again."""
    error = StageFailed(message)
    error.last_outputs = {k: v for k, v in outputs.items() if v is not None}
    error.cost_usd = round(cost_usd, 6)
    return error


class FinalFailure(StageFailed):
    """A failure that running the task again unchanged cannot fix (the same tests fail, Docker is not running, the
    environment is broken): the scheduler does not retry it."""

    retry = False


def _activity(agent: str, skill: str):
    """Record that a skill sub-agent starts or ends for the scheduler task this coroutine runs in (run page: sub-agent
    progress). Best effort: no task, no store or a write problem never affects the work."""
    from ..scheduler import CURRENT_TASK

    current = CURRENT_TASK.get()

    def note(event: str) -> None:
        if current is None or current[0] is None:
            return
        try:
            current[0].append_event({"event": event, "run_id": current[1], "task": current[2], "agent": agent, "skill": skill})
        except Exception:  # noqa: BLE001, S110
            pass
    return note


class SkillRunner:
    def __init__(self, caller: AgentCaller, catalog: SkillCatalog | None = None):
        self._caller = caller
        self._catalog = catalog or SkillCatalog()

    async def run_skill(self, agent: str, skill: str, user: str, run_id: str | None, calls: list[str]) -> tuple[Any, float]:
        spec = self._catalog.skill(skill)
        note = _activity(agent, skill)
        note("skill_started")
        try:
            result = await self._caller.call(agent, self._catalog.system_prompt(agent, skill), user, spec.schema(), run_id)
        except BaseException:
            note("skill_failed")
            raise
        note("skill_done")
        check = check_contract(spec.output_contract, result.data)
        if not check.ok:
            raise ValueError(f"{skill} output breaks {spec.output_contract}: {'; '.join(check.errors[:3])}")
        calls.append(f"{agent}/{skill}@{spec.version}{' (edited for this run)' if spec.edited else ''} via {result.provider}/{result.model}")
        return result.data, result.cost_usd


def chain_hooks(*hooks):
    """Combine several on_stage_approved hooks into one (each decides whether the stage is its own)."""
    def run(stage, decision):
        for hook in hooks:
            hook(stage, decision)
    return run
