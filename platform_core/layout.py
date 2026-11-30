"""Which repository layout a run uses (the profiles' logic is in governance/layout.py).

Resolved once when a run starts (Run Settings) and kept in the run's overrides folder (runs/<id>/overrides/layout.yaml), so
every stage of the run, and the architecture (arch["layout"]), use the same one. Precedence:
  1. the repository's own .agentic/layout.yaml (`extends: <profile>` plus overrides, or a whole profile)
  2. the profile chosen in Run Settings ("Repository layout")
  3. a profile whose `detect` folders are in the repository (e.g. modules/*/src/ and apps/api/src/: modular-monorepo)
  4. python-web-v1, the platform's original layout
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import yaml

from governance import layout as L
from governance.contracts import check_contract

LAYOUT_FILE = ".agentic/layout.yaml"
AUTO = "auto"


def choices() -> list[tuple[str, str]]:
    """(value, label) for Run Settings: Auto, then every profile in patterns/layouts/."""
    return [(AUTO, "Auto (the repository's .agentic/layout.yaml, else detected, else the platform default)"),
            *((name, L.load_profile(name).get("label") or name) for name in L.profile_names())]


def validate(layout: dict[str, Any]) -> list[str]:
    """Problems with a layout: the contract (contracts/layout.schema.json), then every path that would reach outside the
    repository (absolute, a drive letter or '..'), since a repository's own layout file is not trusted."""
    result = check_contract("layout", layout)
    return [*result.errors, *L.unsafe_paths(layout)]


def repo_layout(repo: str | Path | None) -> dict[str, Any] | None:
    """The repository's own layout file, or None."""
    if not repo:
        return None
    path = Path(repo) / LAYOUT_FILE
    if not path.is_file():
        return None
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a valid layout: it must be a mapping")  # noqa: TRY004 - callers report ValueError
    layout = L.merge(L.load_profile(data["extends"]), data) if data.get("extends") else L.merge(L.load_profile(L.DEFAULT), data)
    layout.setdefault("name", f"{Path(repo).name} (repository)")
    problems = validate(layout)
    if problems:
        raise ValueError(f"{path} is not a valid layout: {'; '.join(problems[:5])}")
    return layout


def repo_files(repo: str | Path | None, limit: int = 20_000) -> list[str]:
    """Tracked files of a repository (or the files on disk when it is not a git repository yet)."""
    if not repo or not Path(repo).is_dir():
        return []
    root = Path(repo)
    if (root / ".git").exists():
        proc = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            return proc.stdout.splitlines()[:limit]
    out = []
    for p in root.rglob("*"):
        if p.is_file() and ".git" not in p.parts and ".venv" not in p.parts:
            out.append(p.relative_to(root).as_posix())
            if len(out) >= limit:
                break
    return out


def resolve(choice: str | None, repo: str | Path | None) -> tuple[dict[str, Any], str]:
    """(layout, where it came from) for a run that targets `repo` with the Run Settings choice."""
    own = repo_layout(repo)
    if own is not None:
        return own, f"the repository's {LAYOUT_FILE}"
    choice = (choice or AUTO).strip()
    if choice and choice != AUTO:
        return L.load_profile(choice), "chosen in Run Settings"
    files = repo_files(repo)
    for name in L.profile_names():
        profile = L.load_profile(name)
        if name != L.DEFAULT and L.detect(profile, files):
            return profile, f"detected in the repository ({', '.join(profile.get('detect') or [])})"
    return L.load_profile(L.DEFAULT), "the platform default"


def _overlay_file(store) -> Path:
    return store.path / "overrides" / "layout.yaml"


def save_for_run(store, layout: dict[str, Any], source: str) -> None:
    path = _overlay_file(store)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({**layout, "source": source}, sort_keys=False, allow_unicode=True), encoding="utf-8")


def start_run(store, choice: str | None, repo: str | Path | None) -> tuple[dict[str, Any], str]:
    """Resolve the run's layout when it starts and keep it with the run (a continuing run keeps the one it has)."""
    if _overlay_file(store).exists():
        layout = run_layout(store)
        return layout, layout.get("source", "kept from this run")
    layout, source = resolve(choice, repo)
    save_for_run(store, layout, source)
    return layout, source


def _strip(layout: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in layout.items() if k != "source"}


def current_layout() -> dict[str, Any]:
    """The layout of the run whose overrides folder is active (skills.use_overlay), else the default."""
    from .skills import current_overlay

    overlay = current_overlay()
    path = overlay / "layout.yaml" if overlay else None
    if path is not None and path.is_file():
        return _strip(yaml.safe_load(path.read_text(encoding="utf-8")))
    return L.load_profile(L.DEFAULT)


def run_layout(store) -> dict[str, Any]:
    """The run's layout: the approved architecture's, else the one resolved at the start, else the default."""
    arch = store.path / "artifacts" / "architecture_approved.json"
    if arch.exists():
        data = store.read_artifact("architecture_approved")
        if isinstance(data.get("layout"), dict) and data["layout"].get("components"):
            return data["layout"]
    path = _overlay_file(store)
    if path.is_file():
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    return L.load_profile(L.DEFAULT)


def summary(layout: dict[str, Any], source: str = "") -> str:
    """One line for Run Settings and G-STACK."""
    kinds = "; ".join(f"{k}: {v[0]['code']}" for k, v in (layout.get("components") or {}).items() if v)
    return f"{layout.get('name')} ({source or layout.get('source', '')}) — {kinds}"
