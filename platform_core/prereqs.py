"""Prerequisites setup (blueprint stage P): check what a phase needs, then either install it (auto) or give the exact
PowerShell steps (manual). The catalog is config/prerequisites.yaml.

    python -m platform_core.prereqs                          # check everything, print what is missing
    python -m platform_core.prereqs --mode manual --out SETUP.md   # step-by-step PowerShell guide for what is missing
    python -m platform_core.prereqs --mode auto --phase delivery    # install what is missing up to the delivery phase
    python -m platform_core.prereqs --mode auto --yes        # no confirmation prompt

Auto mode installs from winget, PyPI (a separate tools venv) and Docker Hub official images, and accepts the package licence
terms on your behalf. It never touches secrets or accounts (API keys, passwords, GitHub sign-in) and never runs anything that
needs administrator rights or a restart: for those it gives the manual steps.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "config" / "prerequisites.yaml"
PHASES = ("design", "build", "delivery", "release")
Runner = Callable[[list[str], int], tuple[int, str]]


def run(cmd: list[str], timeout: int = 60) -> tuple[int, str]:
    exe = shutil.which(cmd[0]) or (cmd[0] if Path(cmd[0]).exists() else None)
    if exe is None:
        return 127, f"{cmd[0]} not found"
    env = {**os.environ, "WSL_UTF8": "1"}  # wsl.exe writes UTF-16 unless asked for UTF-8
    try:
        proc = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, check=False, env=env)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except OSError as exc:
        return 126, str(exc)
    stdout = (proc.stdout or "").replace("\x00", "").strip()  # UTF-16 read as UTF-8 leaves a NUL after every letter
    stderr = (proc.stderr or "").replace("\x00", "").strip()
    # a failed command explains itself on stderr (docker image inspect prints "[]" on stdout and the reason on stderr)
    out = (stderr or stdout) if proc.returncode != 0 else (stdout or stderr)
    return proc.returncode, out


def refresh_path() -> None:
    """After a winget install on Windows, pick up the new PATH entries without opening a new terminal."""
    if sys.platform != "win32":
        return
    import winreg

    parts = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, r"Environment")):
        try:
            with winreg.OpenKey(hive, key) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            continue
    if parts:
        os.environ["Path"] = ";".join(parts)


@dataclass
class Item:
    key: str
    label: str
    phase: str
    required: bool
    check: dict[str, Any]
    auto: dict[str, Any]
    manual: list[str]


@dataclass
class Result:
    key: str
    label: str
    phase: str
    required: bool
    status: str  # ok | missing | installed | failed | manual
    detail: str = ""
    steps: list[str] = field(default_factory=list)
    automatable: bool = True

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def catalog(path: Path = CATALOG) -> list[Item]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Item(i["key"], i["label"], i["phase"], bool(i.get("required")), i.get("check") or {}, i.get("auto") or {},
                 list(i.get("manual") or [])) for i in data["items"]]


def in_scope(items: list[Item], phase: str) -> list[Item]:
    if phase == "all":
        return items
    upto = PHASES[: PHASES.index(phase) + 1]
    return [i for i in items if i.phase in upto]


@dataclass
class Prereqs:
    runner: Runner = run
    env: Mapping[str, str] | None = None
    root: Path = ROOT
    tools_venv: Path | None = None

    def _env(self) -> Mapping[str, str]:
        from .envfile import parse

        values = dict(os.environ if self.env is None else self.env)
        env_file = self.root / ".env"
        if self.env is None and env_file.exists():
            for k, v in parse(env_file.read_text(encoding="utf-8-sig")).items():
                values.setdefault(k, v)
        return values

    # -- checks ------------------------------------------------------------------------------

    def check(self, item: Item) -> tuple[bool, str]:
        c = item.check
        if "python" in c:
            want = tuple(int(x) for x in str(c["python"]).split("."))
            return sys.version_info[: len(want)] >= want, sys.version.split()[0]
        if "packages" in c:
            from .preflight import Preflight

            r = Preflight(offline=True).packages()
            return r.ok, r.detail
        if "file" in c:
            path = self.root / c["file"]
            return path.exists(), str(path)
        if "env" in c:
            missing = [n for n in c["env"] if not str(self._env().get(n, "")).strip()]
            return not missing, "set" if not missing else f"missing: {', '.join(missing)}"
        if "env_any" in c:
            found = [n for n in c["env_any"] if str(self._env().get(n, "")).strip()]
            return bool(found), f"set: {', '.join(found)}" if found else f"none of {', '.join(c['env_any'])} set"
        if "tool" in c:
            from .tools import tool_command

            cmd = tool_command(c["tool"])
            return cmd is not None, " ".join(cmd) if cmd else "not installed"
        if "writable" in c:
            path = Path(c["writable"])
            if not path.is_dir():
                return False, f"{path} does not exist"
            try:
                probe = path / ".write-test"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink()
                return True, str(path)
            except OSError as exc:
                return False, f"{path}: {exc}"
        if "command" in c:
            code, out = self.runner(list(c["command"]), 60)
            if code != 0:
                return False, (out or "not found")[:160]
            if "expect" in c and out.strip().lower() != str(c["expect"]).lower():
                return False, f"{out.strip()[:80]} (expected {c['expect']})"
            if "version" in c:
                m = re.search(c["version"], out)
                if not m:
                    return False, f"could not read the version from: {out[:80]}"
                have = tuple(int(g) for g in m.groups())
                want = tuple(int(x) for x in str(c["min"]).split("."))
                return have >= want, out.splitlines()[0][:80]
            return True, out.splitlines()[0][:80] if out else "ok"
        return False, "unknown check"

    def report(self, phase: str = "all", items: list[Item] | None = None) -> list[Result]:
        out = []
        for item in in_scope(items or catalog(), phase):
            ok, detail = self.check(item)
            automatable = "none" not in item.auto and not item.auto.get("admin")
            out.append(Result(item.key, item.label, item.phase, item.required, "ok" if ok else "missing", detail,
                              [] if ok else self.manual_steps(item), automatable))
        return out

    # -- manual ------------------------------------------------------------------------------

    @staticmethod
    def manual_steps(item: Item) -> list[str]:
        return list(item.manual)

    # -- auto --------------------------------------------------------------------------------

    def install(self, item: Item) -> tuple[str, str]:
        """Install one item. Returns (status, detail): installed | failed | manual."""
        a = item.auto
        if "none" in a:
            return "manual", str(a["none"])
        if a.get("admin"):
            return "manual", "needs administrator rights (and usually a restart); run the manual steps in an elevated PowerShell"
        if "winget" in a:
            base = ["winget", "install", "--id", a["winget"], "--exact", "--silent", "--accept-package-agreements",
                    "--accept-source-agreements"]
            code, out = self.runner([*base, "--scope", "user"], 1800)
            if code != 0:
                code, out = self.runner(base, 1800)  # some packages only have a machine-wide installer
            refresh_path()
            return ("installed", f"winget {a['winget']}") if code == 0 else ("failed", out[-300:])
        if "pip_tools" in a:
            venv = self.tools_venv or self._tools_venv()
            python = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
            if not python.exists():
                code, out = self.runner([sys.executable, "-m", "venv", str(venv)], 300)
                if code != 0:
                    return "failed", f"could not create {venv}: {out[-200:]}"
            code, out = self.runner([str(python), "-m", "pip", "install", "--quiet", a["pip_tools"]], 1800)
            return ("installed", f"pip {a['pip_tools']} into {venv}") if code == 0 else ("failed", out[-300:])
        if "pip_platform" in a:
            venv_python = self.root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
            if not venv_python.exists():
                code, out = self.runner([sys.executable, "-m", "venv", str(self.root / ".venv")], 300)
                if code != 0:
                    return "failed", out[-200:]
            code, out = self.runner([str(venv_python), "-m", "pip", "install", "-r", str(self.root / a["pip_platform"])], 3600)
            return ("installed", "platform packages") if code == 0 else ("failed", out[-300:])
        if "docker_pull" in a:
            code, out = self.runner(["docker", "pull", a["docker_pull"]], 1800)
            return ("installed", f"docker image {a['docker_pull']}") if code == 0 else ("failed", out[-300:] or "is Docker running?")
        if "copy" in a:
            src, dst = (self.root / p for p in a["copy"])
            if dst.exists():
                return "installed", f"{dst.name} already exists"
            shutil.copyfile(src, dst)
            return "installed", f"copied {src.name} to {dst.name} (fill in the values yourself)"
        if "mkdir" in a:
            Path(a["mkdir"]).mkdir(parents=True, exist_ok=True)
            return "installed", f"created {a['mkdir']}"
        if "start" in a:
            exe = Path(a["start"])
            if not exe.exists():
                return "failed", f"{exe} not found (install Docker Desktop first)"
            subprocess.Popen([str(exe)], close_fds=True)
            return "installed", f"started {exe.name}; it can take a minute to be ready"
        return "manual", "no automatic install defined"

    def _tools_venv(self) -> Path:
        from .tools import tools_venv

        return tools_venv() or Path("D:/GIT/.agentic-tools")

    def setup(self, phase: str = "all", mode: str = "check", items: list[Item] | None = None) -> list[Result]:
        """check: report only · manual: report with the steps · auto: install what is missing, then check again."""
        items = in_scope(items or catalog(), phase)
        results = self.report(phase, items)
        if mode != "auto":
            return results
        by_key = {i.key: i for i in items}
        final = []
        for r in results:
            if r.status == "ok":
                final.append(r)
                continue
            status, detail = self.install(by_key[r.key])
            if status == "installed":
                ok, check_detail = self.check(by_key[r.key])
                if not ok:
                    status, detail = "failed", f"{detail}; still not found: {check_detail} (open a new terminal, or finish its setup)"
            final.append(Result(r.key, r.label, r.phase, r.required, status, detail,
                                [] if status == "installed" else r.steps, r.automatable))
        return final


# ---- reports --------------------------------------------------------------------------------------


def blocking(results: list[Result], phase: str) -> list[Result]:
    """Required items of the given phase (or earlier) that are still not there."""
    upto = PHASES if phase == "all" else PHASES[: PHASES.index(phase) + 1]
    return [r for r in results if r.required and r.phase in upto and r.status not in ("ok", "installed")]


def markdown(results: list[Result], mode: str, phase: str = "all") -> str:
    icon = {"ok": "✓", "installed": "✓ installed", "missing": "✗ missing", "failed": "✗ failed", "manual": "✋ do it yourself"}
    lines = [f"# Prerequisites ({mode}, phase: {phase})", "", "| Phase | Prerequisite | Status | Detail |", "|---|---|---|---|"]
    lines += [f"| {r.phase} | {r.label}{'' if r.required else ' (optional)'} | {icon.get(r.status, r.status)} | {r.detail} |" for r in results]
    todo = [r for r in results if r.status not in ("ok", "installed")]
    if todo:
        lines += ["", "## Steps", "", "Run these in PowerShell from the platform folder (D:\\GIT\\agentic-platform):", ""]
        for n, r in enumerate(todo, 1):
            why = "" if r.status == "missing" else f" ({r.detail})"
            lines += [f"**{n}. {r.label}**{why}", "", "```powershell", *r.steps, "```", ""]
        lines += ["Then check again:", "", "```powershell", ".\\.venv\\Scripts\\python.exe -m platform_core.prereqs", "```"]
    else:
        lines += ["", "Everything needed is in place."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    from .envfile import load_env

    if hasattr(sys.stdout, "reconfigure"):  # ✓ / ✗ sent to a pipe or file in a non-UTF-8 code page: replace, never crash
        sys.stdout.reconfigure(errors="replace")
    load_env()
    parser = argparse.ArgumentParser(description="Check the prerequisites; install them (auto) or print the PowerShell steps (manual)")
    parser.add_argument("--mode", choices=["check", "manual", "auto"], default="check")
    parser.add_argument("--phase", choices=["all", *PHASES], default="all", help="check what this phase (and the earlier ones) needs")
    parser.add_argument("--yes", action="store_true", help="auto: do not ask before installing")
    parser.add_argument("--out", help="also write the report (with the steps) to this Markdown file")
    args = parser.parse_args(argv)
    pre = Prereqs()
    if args.mode == "auto" and not args.yes:
        missing = [r for r in pre.report(args.phase) if r.status != "ok"]
        auto = [r.label for r in missing if r.automatable]
        if auto:
            print("Auto mode will install (accepting the package licence terms on your behalf):\n  - " + "\n  - ".join(auto))
            if input("Continue? [y/N] ").strip().lower() != "y":
                print("Nothing installed.")
                return 1
    results = pre.setup(args.phase, args.mode)
    text = markdown(results, args.mode, args.phase)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    return 0 if not blocking(results, args.phase) else 1


if __name__ == "__main__":
    raise SystemExit(main())
