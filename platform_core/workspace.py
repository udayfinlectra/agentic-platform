"""Target-project workspace (blueprint §5.3, §13): A12 Repo Setup, task worktrees, A16 Integrator.

- init_new(): main (README, .gitignore, pytest.ini for the run's layout, .agentic/memory/, and .agentic/layout.yaml when the
  layout is not the platform default) -> development -> topic branch (feature/initial-setup)
- task_worktree(): one git worktree per task on <topic>--<task-id>, created from the topic branch head
- commit_files(): write a bundle into a worktree and commit it (type(scope): summary + Run-Id trailer)
- integrate(): merge task branches into the topic branch one at a time (--no-ff); a conflict aborts and raises
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from governance import layout as L
from governance.git_naming import GitRules, task_branch, work_slug

from .layout import LAYOUT_FILE

IDENTITY = {"GIT_AUTHOR_NAME": "agentic-platform", "GIT_AUTHOR_EMAIL": "agentic-platform@localhost",
            "GIT_COMMITTER_NAME": "agentic-platform", "GIT_COMMITTER_EMAIL": "agentic-platform@localhost"}
APP_PYTEST_INI = Path(__file__).resolve().parents[1] / "config" / "app-pytest.ini"
GITIGNORE = ".env\n*.env\n!.env.example\n__pycache__/\n*.py[cod]\n.venv/\n.pytest_cache/\nnode_modules/\n"


def pytest_ini(layout: dict[str, Any] | None = None) -> str:
    """The application's pytest.ini (config/app-pytest.ini) with the layout's pythonpath and testpaths; the platform default
    layout gives the file unchanged."""
    text = APP_PYTEST_INI.read_text(encoding="utf-8")
    py = (layout or {}).get("python") or {}
    for key in ("pythonpath", "testpaths"):
        if py.get(key):
            value = " ".join(str(v).replace("\\", "/") for v in py[key])
            text = re.sub(rf"(?m)^{key}\s*=.*$", lambda _m, k=key, v=value: f"{k} = {v}", text)
    return text


def layout_file_text(layout: dict[str, Any] | None) -> str | None:
    """What a repository's .agentic/layout.yaml says for this layout: nothing for the platform default, `extends: <name>` for
    one of the platform's profiles (by name: a copy stored with an older architecture still means that profile), else the
    whole layout. A layout changed for one repository comes from that repository's own file, which is never replaced."""
    name = (layout or {}).get("name") or L.DEFAULT
    if name == L.DEFAULT:
        return None
    if name in L.profile_names():
        return f"extends: {name}\n"
    return yaml.safe_dump({k: v for k, v in layout.items() if k != "source"}, sort_keys=False, allow_unicode=True)


class GitError(RuntimeError):
    pass


class MergeConflict(GitError):
    """E5: the Integrator could not merge a task branch."""


@dataclass(frozen=True)
class TaskWorktree:
    task_id: str
    branch: str
    path: Path


class Workspace:
    def __init__(self, repo: str | Path, worktree_root: str | Path, topic: str, rules: GitRules | None = None):
        self.repo = Path(repo)
        self.worktree_root = Path(worktree_root)
        self.topic = topic
        self.rules = rules or GitRules.load()

    # -- git -------------------------------------------------------------------------------

    def git(self, *args: str, cwd: Path | None = None, check: bool = True) -> str:
        proc = subprocess.run(["git", *args], cwd=cwd or self.repo, capture_output=True, text=True,
                              env={**os.environ, **IDENTITY}, check=False)
        if check and proc.returncode != 0:
            raise GitError(f"git {' '.join(args)} failed: {(proc.stderr or proc.stdout).strip()}")
        return proc.stdout.strip()

    def branches(self) -> set[str]:
        return {b.strip("* ").strip() for b in self.git("branch", "--format=%(refname:short)").splitlines() if b.strip()}

    def head(self, ref: str) -> str:
        return self.git("rev-parse", ref)

    # -- A12 Repo Setup --------------------------------------------------------------------

    def init_new(self, title: str, layout: dict[str, Any] | None = None) -> None:
        """A new repository for the run's layout (default: the platform default)."""
        self.repo.mkdir(parents=True, exist_ok=True)
        self.git("init", "-b", self.rules.production)
        (self.repo / "README.md").write_text(f"# {title}\n\nCreated by agentic-platform.\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
        # the application's own pytest settings, so its tests never pick up a configuration from a folder above it
        (self.repo / "pytest.ini").write_text(pytest_ini(layout), encoding="utf-8")
        if (layout or {}).get("memory", True) is not False:  # memory: false keeps project memory out of the repository
            memory = self.repo / ".agentic" / "memory"
            memory.mkdir(parents=True, exist_ok=True)
            (memory / "project.md").write_text(f"# {title}\n\nProject memory (blueprint §13).\n", encoding="utf-8")
        own = layout_file_text(layout)
        if own and not (self.repo / LAYOUT_FILE).exists():  # later runs on this repository resolve the same layout
            (self.repo / LAYOUT_FILE).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / LAYOUT_FILE).write_text(own, encoding="utf-8", newline="\n")
        self.git("add", "-A")
        self.git("commit", "-m", "chore(setup): initial commit")
        self.git("branch", self.rules.integration)
        self.git("branch", self.topic, self.rules.integration)
        self.git("checkout", "-q", self.topic)

    def ensure_topic(self) -> None:
        if self.topic not in self.branches():
            base = self.rules.production if self.topic.startswith("hot_fix/") else self.rules.integration
            self.git("branch", self.topic, base)

    # -- task worktrees ----------------------------------------------------------------------

    def task_worktree(self, task_id: str) -> TaskWorktree:
        branch = task_branch(self.rules, self.topic, task_id)
        return self.branch_worktree(branch, self.topic, task_id, work_slug(branch).replace("--", "__"))

    def branch_worktree(self, branch: str, base: str, task_id: str = "", folder: str = "") -> TaskWorktree:
        """A fresh worktree on `branch`, created from `base` (an existing branch of that name is recreated)."""
        path = self.worktree_root / (folder or branch.replace("/", "_"))
        if path.exists():
            self.git("worktree", "remove", "--force", str(path), check=False)
            shutil.rmtree(path, ignore_errors=True)
        if branch in self.branches():
            self.git("branch", "-D", branch)
        self.worktree_root.mkdir(parents=True, exist_ok=True)
        self.git("worktree", "add", "-q", "-b", branch, str(path), base)
        return TaskWorktree(task_id or branch, branch, path)

    def fix_worktree(self, task_id: str) -> TaskWorktree:
        """A worktree on <topic>--<task-id> that keeps the fixes of earlier rounds: the branch is reused while it still
        contains the topic's head, else it is recreated from the topic (the topic moved, e.g. after a send back to Build)."""
        branch = task_branch(self.rules, self.topic, task_id)
        folder = work_slug(branch).replace("--", "__")
        if branch not in self.branches() or not self.is_merged(self.topic, branch):
            return self.branch_worktree(branch, self.topic, task_id, folder)
        path = self.worktree_root / folder
        if path.exists():
            self.git("worktree", "remove", "--force", str(path), check=False)
            shutil.rmtree(path, ignore_errors=True)
        self.git("worktree", "prune", check=False)
        self.worktree_root.mkdir(parents=True, exist_ok=True)
        self.git("worktree", "add", "-q", str(path), branch)
        return TaskWorktree(task_id, branch, path)

    def commits_ahead(self, branch: str, of: str | None = None) -> int:
        """How many commits `branch` has that `of` (default: the topic) does not."""
        if branch not in self.branches():
            return 0
        return int(self.git("rev-list", "--count", f"{of or self.topic}..{branch}") or 0)

    def checkout_worktree(self, ref: str, name: str) -> Path:
        """A detached worktree at `ref` (read-only use, e.g. applying a previously approved commit)."""
        path = self.worktree_root / name
        if path.exists():
            self.git("worktree", "remove", "--force", str(path), check=False)
            shutil.rmtree(path, ignore_errors=True)
        self.worktree_root.mkdir(parents=True, exist_ok=True)
        self.git("worktree", "add", "-q", "--detach", str(path), ref)
        return path

    def is_merged(self, branch: str, into: str) -> bool:
        return subprocess.run(["git", "merge-base", "--is-ancestor", branch, into], cwd=self.repo, capture_output=True,
                              check=False).returncode == 0

    def commit_files(self, wt: TaskWorktree, files: list[dict[str, str]], message: str, run_id: str) -> str:
        for f in files:
            target = wt.path / f["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f["content"], encoding="utf-8", newline="\n")
        self.git("add", "-A", cwd=wt.path)
        self.git("commit", "-q", "--allow-empty", "-m", message, "-m", f"Run-Id: {run_id}", cwd=wt.path)
        return self.git("rev-parse", "HEAD", cwd=wt.path)

    def remove_worktree(self, wt: TaskWorktree, delete_branch: bool = False) -> None:
        self.git("worktree", "remove", "--force", str(wt.path), check=False)
        shutil.rmtree(wt.path, ignore_errors=True)
        if delete_branch:
            self.git("branch", "-D", wt.branch, check=False)

    # -- A16 Integrator ------------------------------------------------------------------------

    def integrate(self, branches: list[str]) -> list[str]:
        """Merge task branches into the topic branch in the given order. Returns merged branches."""
        self.git("checkout", "-q", self.topic)
        merged = []
        for branch in branches:
            proc = subprocess.run(["git", "merge", "--no-ff", "-q", "-m", f"chore(integrate): merge {branch}", branch],
                                  cwd=self.repo, capture_output=True, text=True, env={**os.environ, **IDENTITY}, check=False)
            if proc.returncode != 0:
                self.git("merge", "--abort", check=False)
                raise MergeConflict(f"merging {branch} into {self.topic} failed (E5): {(proc.stdout + proc.stderr).strip()[:400]}")
            merged.append(branch)
        return merged

    def files_on_topic(self) -> list[str]:
        return sorted(self.git("ls-tree", "-r", "--name-only", self.topic).splitlines())
