"""Branch naming rules (blueprint §12, config/git.yaml).

feature/<name> · bug_fix/<name> · hot_fix/<name> · infra/<name> · cicd/<name> · feature/initial-setup
task branch:            <topic>--<task-id>
skill sub-agent branch: <topic>--<agent>-<skill>
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "git.yaml"
WORK_TYPES = ("new_development", "enhancement", "bug_fix", "hot_fix", "infra", "cicd")


@dataclass(frozen=True)
class GitRules:
    prefixes: dict[str, str]
    production: str = "main"
    integration: str = "development"
    task_separator: str = "--"
    name_pattern: str = r"^[a-z0-9]+(-[a-z0-9]+)*$"
    name_max_length: int = 40
    base_branch: dict[str, str] = field(default_factory=lambda: {"hot_fix": "main", "default": "development"})
    pr_into: dict[str, str] = field(default_factory=lambda: {"hot_fix": "main", "default": "development"})

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> GitRules:
        long_lived = data.get("long_lived") or {}
        return cls(
            prefixes=dict(data["prefixes"]),
            production=long_lived.get("production", "main"),
            integration=long_lived.get("integration", "development"),
            task_separator=data.get("task_separator", "--"),
            name_pattern=data.get("name_pattern", cls.name_pattern),
            name_max_length=int(data.get("name_max_length", 40)),
            base_branch=dict(data.get("base_branch") or {"hot_fix": "main", "default": "development"}),
            pr_into=dict(data.get("pr_into") or {"hot_fix": "main", "default": "development"}),
        )

    @classmethod
    def load(cls, path: str | Path | None = None) -> GitRules:
        return cls.from_mapping(yaml.safe_load(Path(path or DEFAULT_PATH).read_text(encoding="utf-8")))


def slugify(text: str, max_length: int = 40) -> str:
    """'Leave approval e-mail (v2)!' -> 'leave-approval-e-mail-v2'; trimmed on a word boundary."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    if len(slug) > max_length:
        cut = slug[:max_length]
        slug = cut.rsplit("-", 1)[0] if "-" in cut else cut
    return slug


def topic_branch(rules: GitRules, work_type: str, name: str) -> str:
    if work_type not in rules.prefixes:
        raise ValueError(f"unknown work type {work_type!r}; expected one of {sorted(rules.prefixes)}")
    slug = "initial-setup" if work_type == "new_development" else slugify(name, rules.name_max_length)
    if not slug:
        raise ValueError("branch name is empty after normalising")
    return rules.prefixes[work_type] + slug


def task_branch(rules: GitRules, topic: str, task_id: str) -> str:
    return f"{topic}{rules.task_separator}{slugify(task_id, rules.name_max_length)}"


def subagent_branch(rules: GitRules, topic: str, agent: str, skill: str) -> str:
    short_agent = agent.split("-")[0]  # a05-backend -> a05
    return f"{topic}{rules.task_separator}{short_agent}-{slugify(skill, rules.name_max_length)}"


def base_branch(rules: GitRules, work_type: str) -> str:
    return rules.base_branch.get(work_type, rules.base_branch["default"])


def pr_target(rules: GitRules, work_type: str) -> str:
    return rules.pr_into.get(work_type, rules.pr_into["default"])


def work_slug(topic: str) -> str:
    """feature/leave-email -> feature-leave-email (folder name for docs/agentic/<work>/ and worktrees)."""
    return topic.replace("/", "-")


def validate_branch(rules: GitRules, branch: str) -> list[str]:
    """Return a list of problems; empty means the branch name follows the conventions."""
    if branch in (rules.production, rules.integration):
        return []
    topic, sep, rest = branch.partition(rules.task_separator)
    prefix = next((p for p in rules.prefixes.values() if topic.startswith(p)), None)
    errors: list[str] = []
    if prefix is None:
        return [f"{branch!r} must start with one of {sorted(set(rules.prefixes.values()))}"]
    name = topic[len(prefix):]
    pattern = re.compile(rules.name_pattern)
    if not pattern.match(name):
        errors.append(f"name {name!r} must be lowercase words joined by '-' (a-z, 0-9)")
    if len(name) > rules.name_max_length:
        errors.append(f"name {name!r} is longer than {rules.name_max_length} characters")
    if "/" in name:
        errors.append(f"name {name!r} must not contain '/' (use {rules.task_separator!r} for task branches)")
    if sep and (not rest or not pattern.match(rest)):
        errors.append(f"task part {rest!r} must be lowercase words joined by '-'")
    return errors
