"""W5 Infra checks T01–T07 for Terraform written by the agent, and E6 detection from a plan (blueprint §10). No LLM.

T01 bundle         contract, file scope = the layout's Terraform folder (python-web-v1: infra/**), secrets, size (K01–K06)
T02 provider       Docker provider (kreuzwerker/docker) with a version constraint; no cloud providers in the local profile
T03 local state    a `backend "local"` block and nothing else (no remote backend, no `cloud {}`); state lives outside the repo
T04 secrets        secret-like variables are `sensitive = true` and have no default; no literal credentials
T05 services       every service of the deployment view has a docker_container publishing its ports
T06 images         external images are pinned to a tag (no `latest`, no untagged image)
T07 versions       `required_version` is set

destructive_changes(plan_json) lists resources a plan deletes or replaces (E6). infra_dir(layout) is where the Terraform goes
in the repository (release.infra_dir of the layout; python-web-v1: infra/, modular-monorepo: infra/terraform/envs/local/).
"""

from __future__ import annotations

import re
from typing import Any

from . import layout as L
from .code_checks import check_bundle
from .urs_checks import CheckResult, failures

CLOUD_PROVIDERS = re.compile(r'^\s*provider\s+"(aws|azurerm|google|kubernetes|helm|digitalocean)"', re.MULTILINE)
SECRET_NAME = re.compile(r"(secret|password|passwd|token|api_key|apikey|private_key)", re.IGNORECASE)


def _r(cid: str, name: str, problems: list[str]) -> CheckResult:
    return CheckResult(cid, name, not problems, tuple(problems))


def infra_dir(layout: dict[str, Any] | None = None) -> str:
    """The Terraform folder of a repository layout, ending in "/" (no layout, one without it, or one naming the repository
    root: the default profile's; Terraform never sits at the root, where its .gitignore would replace the repository's)."""
    default = L.norm_dir(L.load_profile(L.DEFAULT)["release"]["infra_dir"])
    return L.norm_dir(((layout or {}).get("release") or {}).get("infra_dir") or "") or default


def hcl_blocks(text: str, kind: str) -> list[tuple[str, str]]:
    """Return (label, body) for top-level blocks like `variable "x" { ... }` (brace matching, good enough for HCL we check)."""
    out = []
    for m in re.finditer(rf'^\s*{kind}\s+"([^"]+)"(?:\s+"([^"]+)")?\s*\{{', text, re.MULTILINE):
        depth, i = 1, m.end()
        while i < len(text) and depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        label = m.group(2) or m.group(1)
        out.append((label if kind != "resource" else f"{m.group(1)}.{m.group(2)}", text[m.end():i - 1]))
    return out


def check_terraform(bundle: dict[str, Any], deployment: dict[str, Any], profile: str = "local",
                    layout: dict[str, Any] | None = None) -> list[CheckResult]:
    """T01–T07 for the agent's Terraform; every file must be inside the layout's Terraform folder (infra_dir)."""
    base = check_bundle(bundle, [f"{infra_dir(layout)}**"])
    results = [_r("T01", "bundle", failures(base))]
    if not base[0].ok:
        return results
    tf = "\n".join(f["content"] for f in bundle["files"] if f["path"].endswith(".tf"))

    problems = []
    if not re.search(r'source\s*=\s*"kreuzwerker/docker"', tf):
        problems.append('required_providers has no docker provider (source = "kreuzwerker/docker")')
    elif not re.search(r'source\s*=\s*"kreuzwerker/docker"\s*\n\s*version\s*=\s*"[^"]+"|version\s*=\s*"[^"]+"\s*\n\s*source\s*=\s*"kreuzwerker/docker"', tf):
        problems.append("the docker provider has no version constraint")
    if profile == "local":
        problems += [f"provider {m.group(1)!r} is not allowed in the local profile" for m in CLOUD_PROVIDERS.finditer(tf)]
    results.append(_r("T02", "provider", problems))

    backends = re.findall(r'backend\s+"([^"]+)"', tf)
    problems = []
    if "local" not in backends:
        problems.append('no backend "local" block (state must stay on this machine)')
    problems += [f'backend "{b}" is not allowed in the local profile' for b in backends if b != "local" and profile == "local"]
    if re.search(r"^\s*cloud\s*\{", tf, re.MULTILINE):
        problems.append("a `cloud {}` block sends state to Terraform Cloud")
    if re.search(r'backend\s+"local"\s*\{[^}]*\bpath\s*=', tf):
        problems.append("the local backend path is set in code; the platform passes it at init (state stays outside the repo)")
    results.append(_r("T03", "local state", problems))

    problems = []
    for name, body in hcl_blocks(tf, "variable"):
        if SECRET_NAME.search(name):
            if not re.search(r"sensitive\s*=\s*true", body):
                problems.append(f"variable {name} looks secret but is not sensitive = true")
            if re.search(r"^\s*default\s*=", body, re.MULTILINE):
                problems.append(f"variable {name} looks secret but has a default value")
    if re.search(r'(?i)(password|secret|token|api_key)\s*=\s*"[^"$\s]{6,}"', tf):
        problems.append("a credential is written as a literal; pass it through a sensitive variable")
    if any(f["path"].endswith((".tfvars", ".tfstate")) for f in bundle["files"]):
        problems.append(".tfvars / .tfstate files must not be committed")
    results.append(_r("T04", "secrets", problems))

    containers = {label.split(".", 1)[1]: body for label, body in hcl_blocks(tf, "resource") if label.startswith("docker_container.")}
    problems = []
    for svc in deployment.get("services", []):
        key = svc["name"].replace("-", "_")
        body = containers.get(svc["name"]) or containers.get(key)
        if body is None:
            problems.append(f"no docker_container for service {svc['name']!r}")
            continue
        for port in svc.get("ports", []):
            host, _, inner = str(port).partition(":")
            inner = inner or host
            if not re.search(rf"internal\s*=\s*{inner}\b", body) or not re.search(rf"external\s*=\s*{host}\b", body):
                problems.append(f"docker_container.{key} does not publish {port}")
    results.append(_r("T05", "services", problems))

    problems = []
    for m in re.finditer(r'\bname\s*=\s*"([a-z0-9][\w./-]*?)(?::([\w.-]+))?"', "\n".join(b for lbl, b in hcl_blocks(tf, "resource") if lbl.startswith("docker_image."))):
        image, tag = m.group(1), m.group(2)
        if "/" in image or image in {"postgres", "redis", "nginx", "mysql", "mongo", "rabbitmq"}:
            if not tag:
                problems.append(f"image {image} has no tag")
            elif tag == "latest":
                problems.append(f"image {image} uses the latest tag")
    results.append(_r("T06", "images", problems))
    results.append(_r("T07", "versions", [] if re.search(r'required_version\s*=\s*"[^"]+"', tf) else ["terraform required_version is not set"]))
    return results


def destructive_changes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Resources that `terraform show -json <plan>` says will be deleted or replaced."""
    out = []
    for rc in plan.get("resource_changes", []):
        actions = rc.get("change", {}).get("actions", [])
        if "delete" in actions:
            out.append({"address": rc.get("address"), "action": "replace" if "create" in actions else "delete"})
    return out


def plan_summary(plan: dict[str, Any]) -> dict[str, int]:
    counts = {"create": 0, "update": 0, "replace": 0, "delete": 0, "no-op": 0}
    for rc in plan.get("resource_changes", []):
        actions = rc.get("change", {}).get("actions", [])
        key = ("replace" if "create" in actions else "delete") if "delete" in actions else (actions[0] if actions else "no-op")
        counts[key if key in counts else "no-op"] += 1
    return counts
