"""Skill catalog (blueprint §14): agents/<id>/{role.md, skills.yaml} + skills/<name>/{SKILL.md, skill.yaml}.

An agent may only use skills mapped to it; the system prompt is role + skill instructions, and the
output schema is the skill's contract. Prompts live in files, never in flows.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from governance.contracts import load_contract

ROOT = Path(__file__).resolve().parents[1]


class SkillError(LookupError):
    pass


@dataclass(frozen=True)
class Skill:
    name: str
    version: str
    instructions: str
    output_contract: str
    tools: tuple[str, ...]

    def schema(self) -> dict[str, Any]:
        schema = dict(load_contract(self.output_contract))
        for key in ("$schema", "$id", "title"):  # keep the schema sent to vendors minimal
            schema.pop(key, None)
        return schema


@dataclass(frozen=True)
class AgentSpec:
    agent_id: str
    role: str
    skills: dict[str, str]  # name -> pinned version


class SkillCatalog:
    def __init__(self, root: str | Path = ROOT):
        self.root = Path(root)

    @cache  # noqa: B019 - catalog objects are long-lived and few
    def skill(self, name: str) -> Skill:
        folder = self.root / "skills" / name
        if not folder.is_dir():
            raise SkillError(f"skill {name!r} not found in {folder.parent}")
        meta = yaml.safe_load((folder / "skill.yaml").read_text(encoding="utf-8"))
        return Skill(name, str(meta["version"]), (folder / "SKILL.md").read_text(encoding="utf-8").strip(),
                     meta["output_contract"], tuple(meta.get("tools") or ()))

    @cache  # noqa: B019
    def agent(self, agent_id: str) -> AgentSpec:
        folder = self.root / "agents" / agent_id
        if not folder.is_dir():
            raise SkillError(f"agent {agent_id!r} not found in {folder.parent}")
        mapping = yaml.safe_load((folder / "skills.yaml").read_text(encoding="utf-8"))
        return AgentSpec(agent_id, (folder / "role.md").read_text(encoding="utf-8").strip(),
                         {s["name"]: str(s["version"]) for s in mapping.get("skills", [])})

    def resolve(self, agent_id: str, skill_name: str) -> tuple[AgentSpec, Skill]:
        agent = self.agent(agent_id)
        if skill_name not in agent.skills:
            raise SkillError(f"agent {agent_id} is not mapped to skill {skill_name!r} (mapped: {sorted(agent.skills)})")
        skill = self.skill(skill_name)
        if skill.version != agent.skills[skill_name]:
            raise SkillError(f"{agent_id} pins {skill_name}@{agent.skills[skill_name]} but the catalog has {skill.version}")
        return agent, skill

    def system_prompt(self, agent_id: str, skill_name: str) -> str:
        agent, skill = self.resolve(agent_id, skill_name)
        return (f"{agent.role}\n\n---\n\n{skill.instructions}\n\n---\n\n"
                "Return only JSON that matches the provided output schema.")
