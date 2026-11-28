"""Stage P: Preflight (blueprint §5). Checks prerequisites; installs nothing.

    python -m platform_core.preflight            # all checks, live-LLM keys required
    python -m platform_core.preflight --offline  # skip LLM key and Langflow checks
    python -m platform_core.preflight --json out.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
Runner = Callable[[list[str]], tuple[int, str]]
HttpGet = Callable[[str], int]


@dataclass(frozen=True)
class CheckResult:
    name: str
    group: str
    ok: bool
    required: bool
    detail: str
    fix: str = ""


def run_command(cmd: list[str]) -> tuple[int, str]:
    exe = shutil.which(cmd[0])
    if exe is None:
        return 127, f"{cmd[0]} not found"
    try:
        proc = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=30, check=False)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    return proc.returncode, (out if proc.returncode == 0 or not err else err) or out or err


def http_get(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status
    except Exception:  # noqa: BLE001
        return 0


@dataclass
class Preflight:
    runner: Runner = run_command
    get: HttpGet = http_get
    env: Mapping[str, str] | None = None
    langflow_url: str = "http://127.0.0.1:7860/health"
    offline: bool = False
    release: bool = False  # --release: the local-deployment checks (Terraform + Docker provider) become required
    path_exists: Callable[[str], bool] = os.path.exists

    def _env(self) -> Mapping[str, str]:
        return os.environ if self.env is None else self.env

    # -- individual checks ----------------------------------------------------------------

    def python_version(self) -> CheckResult:
        ok = sys.version_info[:2] >= (3, 13)
        return CheckResult("python", "platform", ok, True, sys.version.split()[0], "Use Python 3.13 (.venv)")

    def packages(self) -> CheckResult:
        missing, mismatched = [], []
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
            req = line.split("#")[0].strip()
            if not req:
                continue
            name, _, pinned = req.partition("==")
            try:
                installed = version(name.strip())
            except PackageNotFoundError:
                missing.append(name.strip())
                continue
            if pinned and installed != pinned.strip():
                mismatched.append(f"{name}=={installed} (want {pinned})")
        ok = not missing and not mismatched
        detail = "all requirements installed" if ok else "; ".join([*(f"missing {m}" for m in missing), *mismatched])
        return CheckResult("packages", "platform", ok, True, detail, r".venv\Scripts\uv pip install -r requirements.txt")

    def llm_config(self) -> CheckResult:
        from platform_core.llm import ConfigError, load_config

        try:
            cfg = load_config(env=self._env())
        except ConfigError as exc:
            return CheckResult("llm-config", "platform", False, True, str(exc), "Fix config/llm.yaml")
        return CheckResult("llm-config", "platform", True, True, f"{len(cfg.profiles)} profiles, {len(cfg.agents)} agents")

    def llm_credentials(self) -> CheckResult:
        from platform_core.llm import ConfigError, load_config

        try:
            cfg = load_config(env=self._env())
        except ConfigError as exc:
            return CheckResult("llm-keys", "platform", False, not self.offline, str(exc))
        used = {cfg.profiles[p].provider for p in set(cfg.agents.values())}
        names = sorted({cfg.providers[p].credential for p in used if cfg.providers[p].credential})
        missing = [n for n in names if not self._env().get(n, "").strip()]
        detail = f"set: {', '.join(n for n in names if n not in missing) or '-'}" + (f"; missing: {', '.join(missing)}" if missing else "")
        return CheckResult("llm-keys", "platform", not missing, not self.offline, detail,
                           "Put the key(s) in .env (values are never read by preflight beyond 'is set')")

    def langflow(self) -> CheckResult:
        code = self.get(self.langflow_url)
        return CheckResult("langflow", "platform", code == 200, not self.offline,
                           f"{self.langflow_url} -> {code or 'unreachable'}", r".venv\Scripts\langflow run --env-file .env")

    def git_identity(self) -> CheckResult:
        code, ver = self.runner(["git", "--version"])
        _, name = self.runner(["git", "config", "user.name"])
        _, email = self.runner(["git", "config", "user.email"])
        ok = code == 0 and bool(name) and bool(email)
        return CheckResult("git", "git", ok, True, ver if ok else "git missing or user.name/user.email unset",
                           "git config --global user.name ... / user.email ...")

    def github_cli(self) -> CheckResult:
        code, out = self.runner(["gh", "auth", "status"])
        return CheckResult("gh", "git", code == 0, True, "logged in" if code == 0 else out[:120], "gh auth login --web")

    def docker(self) -> CheckResult:
        code, out = self.runner(["docker", "info", "--format", "{{.ServerVersion}}"])
        return CheckResult("docker", "docker", code == 0, True, f"engine {out}" if code == 0 else out[:120],
                           "Start Docker Desktop (needs virtualization + WSL 2)")

    def compose(self) -> CheckResult:
        code, out = self.runner(["docker", "compose", "version", "--short"])
        return CheckResult("compose", "docker", code == 0, True, out[:60], "Install Docker Desktop")

    def terraform(self) -> CheckResult:
        """Release (S17/S19, local profile): Terraform >= 1.9, the version the generated code requires."""
        code, out = self.runner(["terraform", "-version"])
        first = out.splitlines()[0] if out else ""
        if code != 0:
            return CheckResult("terraform", "deploy", False, self.release, out[:80] or "not installed", "winget install Hashicorp.Terraform")
        import re

        m = re.search(r"v(\d+)\.(\d+)", first)
        ok = bool(m) and (int(m.group(1)), int(m.group(2))) >= (1, 9)
        return CheckResult("terraform", "deploy", ok, self.release, first, "Terraform 1.9 or later: winget upgrade Hashicorp.Terraform")

    # -- local deployment: Terraform's Docker provider on this machine ------------------------

    def docker_linux(self) -> CheckResult:
        """The app and database images are Linux images: Docker Desktop must be in Linux containers mode."""
        code, out = self.runner(["docker", "info", "--format", "{{.OSType}}"])
        if code != 0:
            return CheckResult("docker linux mode", "deploy", False, self.release, "engine not reachable", "Start Docker Desktop")
        ok = out.strip().lower() == "linux"
        return CheckResult("docker linux mode", "deploy", ok, self.release, out.strip()[:60],
                           "Docker Desktop: right-click the tray icon -> Switch to Linux containers")

    def docker_provider_endpoint(self) -> CheckResult:
        """kreuzwerker/docker talks to the engine itself (not through the CLI): on Windows npipe:////./pipe/docker_engine,
        or DOCKER_HOST when it is set."""
        host = self._env().get("DOCKER_HOST", "")
        if host:
            return CheckResult("docker endpoint", "deploy", True, self.release, f"DOCKER_HOST={host}", "")
        if sys.platform != "win32":
            ok = Path("/var/run/docker.sock").exists()
            return CheckResult("docker endpoint", "deploy", ok, self.release, "/var/run/docker.sock" + ("" if ok else " missing"),
                               "Start Docker, or set DOCKER_HOST")
        pipe = r"\\.\pipe\docker_engine"
        ok = self.path_exists(pipe)
        return CheckResult("docker endpoint", "deploy", ok, self.release, pipe + ("" if ok else " not found"),
                           "Start Docker Desktop (it creates the docker_engine pipe the Terraform Docker provider uses), or set DOCKER_HOST")

    def terraform_provider(self) -> CheckResult:
        """The first `terraform init` downloads kreuzwerker/docker from registry.terraform.io unless the plugin cache has it."""
        cfg = self._delivery_config()
        cache = (cfg.get("terraform") or {}).get("plugin_cache_dir") or self._env().get("TF_PLUGIN_CACHE_DIR", "")
        if cache and any(Path(cache).glob("registry.terraform.io/kreuzwerker/docker/*")):
            return CheckResult("docker provider", "deploy", True, False, f"cached in {cache}", "")
        status = self.get("https://registry.terraform.io/.well-known/terraform.json")
        return CheckResult("docker provider", "deploy", status == 200, False,
                           "registry.terraform.io reachable; the first init downloads kreuzwerker/docker" if status == 200
                           else "registry.terraform.io not reachable and no cached provider",
                           "Allow access to registry.terraform.io once, or set terraform.plugin_cache_dir in config/delivery.yaml "
                           "to a folder that holds the provider")

    def terraform_state_dir(self) -> CheckResult:
        """Local state lives outside the repository (config/delivery.yaml -> terraform.state_dir)."""
        state_dir = (self._delivery_config().get("terraform") or {}).get("state_dir") or ""
        if not state_dir:
            return CheckResult("terraform state dir", "deploy", False, self.release, "terraform.state_dir not set", "Set it in config/delivery.yaml")
        path = Path(state_dir)
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return CheckResult("terraform state dir", "deploy", True, self.release, str(path), "")
        except OSError as exc:
            return CheckResult("terraform state dir", "deploy", False, self.release, f"{path}: {exc}", "Pick a writable folder outside the repo")

    def _delivery_config(self) -> dict:
        import yaml

        path = ROOT / "config" / "delivery.yaml"
        try:
            return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, ValueError):
            return {}

    def delivery_tools(self) -> list[CheckResult]:
        """Scanners and checkers (blueprint §5): optional; a missing one is reported `not_run` by its stage."""
        from .tools import tool_command

        out = []
        for name, group in (("tflint", "infra"), ("checkov", "infra"), ("actionlint", "cicd"), ("act", "cicd"), ("trivy", "security"),
                            ("gitleaks", "security"), ("semgrep", "security"), ("bandit", "security"), ("k6", "performance")):
            cmd = tool_command(name)
            out.append(CheckResult(name, group, cmd is not None, False, " ".join(cmd) if cmd else "not installed",
                                   f"powershell -ExecutionPolicy Bypass -File scripts\\install-tools.ps1 -Only {name}"))
        return out

    # -- run --------------------------------------------------------------------------------

    def checks(self) -> list[Callable[[], CheckResult]]:
        return [self.python_version, self.packages, self.llm_config, self.llm_credentials, self.langflow,
                self.git_identity, self.github_cli, self.docker, self.compose, self.terraform, self.docker_linux,
                self.docker_provider_endpoint, self.terraform_provider, self.terraform_state_dir]

    def run(self) -> list[CheckResult]:
        with ThreadPoolExecutor(max_workers=8) as pool:  # checks run in parallel (blueprint §5)
            results = list(pool.map(lambda fn: fn(), self.checks()))
        return results + self.delivery_tools()


def passed(results: list[CheckResult]) -> bool:
    return all(r.ok or not r.required for r in results)


def main(argv: list[str] | None = None) -> int:
    from .envfile import load_env

    load_env()
    parser = argparse.ArgumentParser(description="agentic-platform preflight")
    parser.add_argument("--offline", action="store_true", help="do not require LLM keys or a running Langflow")
    parser.add_argument("--json", metavar="PATH", help="also write the report as JSON")
    parser.add_argument("--release", action="store_true",
                        help="also require the local deployment prerequisites (Terraform 1.9+, Docker provider endpoint, state folder)")
    args = parser.parse_args(argv)
    results = Preflight(offline=args.offline, release=args.release).run()
    width = max(len(r.name) for r in results)
    for r in results:
        mark = "PASS" if r.ok else ("FAIL" if r.required else "warn")
        print(f"{mark}  {r.group:<8} {r.name:<{width}}  {r.detail}" + ("" if r.ok else f"   -> {r.fix}"))
    ok = passed(results)
    print("\nPreflight " + ("passed" if ok else "FAILED (E4: fix the FAIL rows, then re-run)"))
    if args.json:
        Path(args.json).write_text(json.dumps([asdict(r) for r in results], indent=2), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
