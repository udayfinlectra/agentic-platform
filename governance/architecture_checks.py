"""Deterministic architecture checks A01–A11 (blueprint §7.3). No LLM.

A01 contract       architecture matches contracts/architecture.schema.json
A02 FR ownership   every FR is owned by at least one component; component refs exist
A03 NFR approach   every NFR has an nfr_mapping entry; mapped components exist
A04 components     ids unique; depends_on resolve; no dependency cycles
A05 module paths   unique, under the stack's module roots, and not nested in each other (Planner file scopes)
A06 data model     every requirements entity is modelled; every table has one primary key; foreign keys resolve
A07 API coverage   every API need is served by an endpoint; endpoint FR refs and components exist
A08 API shape      paths start with /api/; no duplicate method + path
A09 threats        every threat has a mitigation, components that exist, and a unique test id
A10 deployment     service names unique; host ports unique; depends_on resolve; every component runs somewhere
A11 decisions      at least one decision record, each with a rationale
A12 app entry      app_entry names a backend component, a module file inside that component's path, and an object
"""

from __future__ import annotations

import re
from typing import Any

from .contracts import check_contract
from .urs_checks import CheckResult

DEFAULT_ENTRY = {"module": "backend.app.main", "object": "app", "component_id": ""}  # architectures from before app_entry


def entry_point(arch: dict[str, Any]) -> dict[str, Any]:
    """Where the whole backend application starts: {module, object, component_id, file, target ("module:object"), routers}.
    Tests import it, the container runs it, and the owning component's build task writes it."""
    entry = {**DEFAULT_ENTRY, **(arch.get("app_entry") or {})}
    file = entry["module"].replace(".", "/") + ".py"
    routers = [c["module_path"].replace("\\", "/").rstrip("/") + "/router.py" for c in arch.get("components", [])
               if c.get("kind") in ("backend", "integration")]
    middleware = [c["module_path"].replace("\\", "/").rstrip("/") + "/" for c in arch.get("components", []) if c.get("kind") == "middleware"]
    return {**entry, "file": file, "target": f"{entry['module']}:{entry['object']}", "routers": routers, "middleware": middleware}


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

    paths = {c["id"]: c["module_path"].replace("\\", "/").rstrip("/") + "/" for c in arch["components"]}
    problems = []
    kind_roots = (arch.get("stack") or {}).get("module_roots") or {}
    tests_root = kind_roots.get("tests")
    kinds = {c["id"]: c["kind"] for c in arch["components"]}
    for cid, p in paths.items():
        if not any(p.startswith(root) for root in module_roots):
            problems.append(f"{cid} module_path {p} is outside the module roots {module_roots}")
        elif tests_root and p.startswith(tests_root):
            problems.append(f"{cid} module_path {p} is under {tests_root}, which is reserved: the planner gives every component its "
                            "own test task there. Do not model tests (or CI, docs) as a component; remove it or move it to runtime code")
        elif kinds[cid] in kind_roots and not p.startswith(kind_roots[kinds[cid]]):
            problems.append(f"{cid} ({kinds[cid]}) module_path {p} must be under the {kinds[cid]} root {kind_roots[kinds[cid]]}")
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
    problems = []
    if not entry:
        problems.append("app_entry is missing: name the module and object that serve the whole backend (e.g. "
                        "{'module': 'backend.app.main', 'object': 'app', 'component_id': 'COMP-01'})")
    elif entry["component_id"] not in comps:
        problems.append(f"app_entry component {entry['component_id']} is not a component")
    else:
        owner = comps[entry["component_id"]]
        file = entry["module"].replace(".", "/") + ".py"
        if owner["kind"] != "backend":
            problems.append(f"app_entry belongs to {owner['id']} ({owner['kind']}); it must be a backend component")
        if not file.startswith(paths[owner["id"]]):
            problems.append(f"app_entry file {file} must be inside {owner['id']} module_path {paths[owner['id']]}")
    add("A12", "app entry", problems)
    return results
