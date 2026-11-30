"""Deterministic architecture checks A01–A11 (blueprint §7.3). No LLM.

A01 contract       architecture matches contracts/architecture.schema.json
A02 FR ownership   every FR is owned by at least one component; component refs exist
A03 NFR approach   every NFR has an nfr_mapping entry; mapped components exist
A04 components     ids unique; depends_on resolve; no dependency cycles
A05 module paths   each matches its kind's folder pattern in the repository layout (governance/layout.py), none is in a
                   reserved folder, none is nested in another, and the folders derived from them (tests, UX) do not collide
A06 data model     every requirements entity is modelled; every table has one primary key; foreign keys resolve
A07 API coverage   every API need is served by an endpoint; endpoint FR refs and components exist
A08 API shape      paths start with /api/; no duplicate method + path
A09 threats        every threat has a mitigation, components that exist, and a unique test id
A10 deployment     service names unique; host ports unique; depends_on resolve; every component runs somewhere
A11 decisions      at least one decision record, each with a rationale
A12 app entry      app_entry names a backend component; the module file is inside that component's path, or the layout fixes
                   the entry (e.g. apps/api/src/api/main.py) and app_entry must name it
"""

from __future__ import annotations

import re
from typing import Any

from . import layout as L
from .contracts import check_contract
from .layout import entry_point  # noqa: F401 - the app entry now follows the architecture's repository layout
from .urs_checks import CheckResult


def _cycles(nodes: dict[str, list[str]]) -> list[str]:
    state: dict[str, int] = {}
    found: list[str] = []

    def visit(n: str, path: list[str]) -> None:
        state[n] = 1
        for m in nodes.get(n, []):
            if state.get(m) == 1:
                found.append(" -> ".join([*path, n, m]))
            elif m in nodes and not state.get(m):
                visit(m, [*path, n])
        state[n] = 2

    for n in nodes:
        if not state.get(n):
            visit(n, [])
    return found


def check_architecture(requirements: dict[str, Any], arch: dict[str, Any], module_roots: list[str]) -> list[CheckResult]:
    results: list[CheckResult] = []

    def add(cid: str, name: str, problems: list[str]) -> None:
        results.append(CheckResult(cid, name, not problems, tuple(problems)))

    contract = check_contract("architecture", arch)
    add("A01", "contract", list(contract.errors))
    if not contract.ok:
        return results

    comps = {c["id"]: c for c in arch["components"]}
    fr_ids = {f["id"] for f in requirements["functional"]}
    nfr_ids = {n["id"] for n in requirements["non_functional"]}
    owned = {r for c in arch["components"] for r in c["fr_refs"]}
    problems = [f"{f} is not owned by any component" for f in sorted(fr_ids - owned)]
    problems += [f"{c['id']} references unknown {r}" for c in arch["components"] for r in c["fr_refs"] if r not in fr_ids]
    problems += [f"{c['id']} references unknown {r}" for c in arch["components"] for r in c["nfr_refs"] if r not in nfr_ids]
    add("A02", "FR ownership", problems)

    mapped = {m["nfr_id"] for m in arch["nfr_mapping"]}
    problems = [f"{n} has no approach in nfr_mapping" for n in sorted(nfr_ids - mapped)]
    problems += [f"nfr_mapping {m['nfr_id']} uses unknown component {c}" for m in arch["nfr_mapping"] for c in m["component_ids"]
                 if c not in comps]
    add("A03", "NFR approach", problems)

    ids = [c["id"] for c in arch["components"]]
    problems = [f"duplicate component id {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    problems += [f"{c['id']} depends on unknown {d}" for c in arch["components"] for d in c["depends_on"] if d not in comps]
    problems += [f"dependency cycle: {cyc}" for cyc in _cycles({c["id"]: c["depends_on"] for c in arch["components"]})]
    add("A04", "components", problems)

    layout = L.of(arch) if arch.get("layout") else None
    paths = {c["id"]: L.norm_dir(c["module_path"]) for c in arch["components"]}
    problems = []
    kinds = {c["id"]: c["kind"] for c in arch["components"]}
    if layout is None:  # no layout in the architecture: the stack's module roots, as before layouts
        kind_roots = (arch.get("stack") or {}).get("module_roots") or {}
        tests_root = kind_roots.get("tests")
        for cid, p in paths.items():
            if not any(p.startswith(root) for root in module_roots):
                problems.append(f"{cid} module_path {p} is outside the module roots {module_roots}")
            elif tests_root and p.startswith(tests_root):
                problems.append(f"{cid} module_path {p} is under {tests_root}, which is reserved: the planner gives every component its "
                                "own test task there. Do not model tests (or CI, docs) as a component; remove it or move it to runtime code")
            elif kinds[cid] in kind_roots and not p.startswith(kind_roots[kinds[cid]]):
                problems.append(f"{cid} ({kinds[cid]}) module_path {p} must be under the {kinds[cid]} root {kind_roots[kinds[cid]]}")
    else:
        for c in arch["components"]:
            cid, p = c["id"], paths[c["id"]]
            reserved = [r for r in layout.get("reserved") or [] if p.startswith(L.norm_dir(r))]
            variants = (layout.get("components") or {}).get(c["kind"]) or []
            if reserved:
                problems.append(f"{cid} module_path {p} is in {reserved[0]}, which is reserved in the {layout['name']} layout (tests, "
                                "docs, infrastructure, contracts ...). Do not model tests, CI or docs as a component; put runtime code "
                                "in its kind's folder")
            elif not variants:
                problems.append(f"{cid}: the {layout['name']} layout has no place for {c['kind']} components "
                                f"(kinds: {', '.join(L.kinds(layout))})")
            elif L.match(layout, c["kind"], p) is None:
                wanted = " or ".join(f"{v['code']} (e.g. {L.example(v['code'])})" for v in variants)
                problems.append(f"{cid} ({c['kind']}) module_path {p} does not fit the {layout['name']} layout: use {wanted}"
                                + ("; the package folder must have the module's name" if any(v.get("package_is_module") for v in variants) else ""))
        derived: dict[str, str] = {}
        for c in arch["components"]:
            cp = L.component_paths(layout, c)
            for key in ("tests", "ux", "contract_tests"):
                if cp[key] and c["kind"] in ("backend", "integration", "middleware", "frontend"):
                    owner = derived.setdefault(f"{key}:{cp[key]}", c["id"])
                    if owner != c["id"]:
                        problems.append(f"{owner} and {c['id']} would share the {key.replace('_', ' ')} folder {cp[key]}: give them "
                                        "different names or module paths")
        if layout.get("app_entry", {}).get("shell"):  # the app shell (main, routers) belongs to the entry owner, not a component
            shell_dirs = {L.norm_dir(s.removesuffix("**")) for s in layout["app_entry"]["shell"] if s.endswith("**")}
            problems += [f"{cid} module_path {p} is the app shell's folder {d}; the shell is written by the app_entry owner"
                         for cid, p in paths.items() for d in shell_dirs if p.startswith(d)]
    for cid, p in paths.items():
        if p.startswith("/") or ".." in p:
            problems.append(f"{cid} module_path {p} must be relative without '..'")
    items = sorted(paths.items(), key=lambda kv: kv[1])
    for i, (a, pa) in enumerate(items):
        for b, pb in items[i + 1:]:
            if pb.startswith(pa):
                problems.append(f"{b} path {pb} is inside {a} path {pa}" if pa != pb else f"{a} and {b} share path {pa}")
    add("A05", "module paths", problems)

    tables = {e["table"] for e in arch["data_model"]}
    modelled = {e["name"] for e in arch["data_model"]}
    problems = [f"entity {e['name']} is not modelled" for e in requirements["data_entities"] if e["name"] not in modelled]
    for e in arch["data_model"]:
        if sum(1 for f in e["fields"] if f["primary_key"]) != 1:
            problems.append(f"{e['table']} must have exactly one primary key")
        for f in e["fields"]:
            if f["type"] == "foreign_key" and f["references"].split(".")[0] not in tables:
                problems.append(f"{e['table']}.{f['name']} references unknown {f['references']!r}")
    add("A06", "data model", problems)

    need_ids = {a["id"] for a in requirements["api_needs"]}
    served = {n for ep in arch["endpoints"] for n in ep["need_refs"]}
    problems = [f"{n} is not served by any endpoint" for n in sorted(need_ids - served)]
    problems += [f"{ep['id']} ({ep['method']} {ep['path']}) uses unknown component {ep['component_id']}" for ep in arch["endpoints"] if ep["component_id"] not in comps]
    problems += [f"{ep['id']} ({ep['method']} {ep['path']}) references unknown {r}" for ep in arch["endpoints"] for r in ep["fr_refs"] if r not in fr_ids]
    problems += [f"{ep['id']} ({ep['method']} {ep['path']}) references unknown {r}" for ep in arch["endpoints"] for r in ep["need_refs"] if r not in need_ids]
    add("A07", "API coverage", problems)

    keys = [(ep["method"], ep["path"]) for ep in arch["endpoints"]]
    problems = [f"{ep['id']} path {ep['path']} must start with /api/" for ep in arch["endpoints"] if not ep["path"].startswith("/api/")]
    problems += [f"duplicate endpoint {m} {p}" for m, p in sorted({k for k in keys if keys.count(k) > 1})]
    add("A08", "API shape", problems)

    test_ids = [t["test_id"] for t in arch["threats"]]
    problems = [] if arch["threats"] else ["no threats modelled"]
    problems += [f"{t['id']} ({t.get('title', t.get('threat', ''))[:80]}) has no mitigation" for t in arch["threats"] if not t["mitigation"].strip()]
    problems += [f"{t['id']} ({t.get('title', t.get('threat', ''))[:80]}) uses unknown component {c}" for t in arch["threats"] for c in t["component_ids"] if c not in comps]
    problems += [f"duplicate test id {i}" for i in sorted({i for i in test_ids if test_ids.count(i) > 1})]
    add("A09", "threats", problems)

    services = arch["deployment"]["services"]
    names = [s["name"] for s in services]
    hosts = [p.split(":")[0] for s in services for p in s["ports"]]
    running = {c for s in services for c in s["component_ids"]}
    problems = [f"duplicate service {n}" for n in sorted({n for n in names if names.count(n) > 1})]
    problems += [f"host port {p} used twice" for p in sorted({p for p in hosts if hosts.count(p) > 1})]
    problems += [f"service {s['name']} depends on unknown {d}" for s in services for d in s["depends_on"] if d not in names]
    problems += [f"{c} does not run in any service" for c in sorted(set(comps) - running)]
    problems += [f"service {s['name']} env var {v!r} looks like a value, not a name" for s in services for v in s["env_vars"]
                 if not re.fullmatch(r"[A-Z][A-Z0-9_]*", v)]
    add("A10", "deployment", problems)

    add("A11", "decisions", ([] if arch["decisions"] else ["no decision records"])
        + [f"{d['id']} has no rationale" for d in arch["decisions"] if not d["rationale"].strip()])

    entry = arch.get("app_entry")
    fixed = (L.of(arch).get("app_entry") or {}) if arch.get("layout") else {}
    problems = []
    if not entry:
        problems.append("app_entry is missing: name the module and object that serve the whole backend (e.g. "
                        "{'module': 'backend.app.main', 'object': 'app', 'component_id': 'COMP-01'})")
    elif entry["component_id"] not in comps:
        problems.append(f"app_entry component {entry['component_id']} is not a component")
    else:
        owner = comps[entry["component_id"]]
        if owner["kind"] != "backend":
            problems.append(f"app_entry belongs to {owner['id']} ({owner['kind']}); it must be a backend component")
        if fixed.get("file"):  # the layout fixes where the app starts; the owner writes it
            if (entry["module"], entry.get("object", "app")) != (fixed["module"], fixed.get("object", "app")):
                problems.append(f"the {L.of(arch)['name']} layout fixes the app entry at {fixed['module']}:{fixed.get('object', 'app')} "
                                f"({fixed['file']}); app_entry must name it (got {entry['module']}:{entry.get('object')})")
        else:
            file = L.entry_point(arch)["file"]
            if not file.startswith(paths[owner["id"]]):
                problems.append(f"app_entry file {file} must be inside {owner['id']} module_path {paths[owner['id']]}")
    add("A12", "app entry", problems)
    return results
