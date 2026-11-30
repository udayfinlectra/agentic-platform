"""Enhancement deltas (blueprint §3.1 W2): what an enhancement changes compared with the architecture in project memory.

The architect receives the current architecture (requirement references removed: they belong to earlier runs) and returns the
full updated architecture. architecture_delta() compares the two deterministically; the planner then builds only the affected
components. A component is affected when it is new, its definition changed, it owns a requirement of this change, or one of
its endpoints is new or changed. A change of repository layout (arch["layout"]; an architecture from before layouts used the
platform default) is reported as layout_changed: every module path may have moved.
"""

from __future__ import annotations

from typing import Any

from governance import layout as L

COMPONENT_FIELDS = ("name", "kind", "responsibility", "module_path", "depends_on")
ENDPOINT_FIELDS = ("summary", "component_id", "request_fields", "response_fields", "auth")


def strip_refs(arch: dict[str, Any]) -> dict[str, Any]:
    """The current architecture as shown to the architect: no FR/NFR references from earlier runs."""
    return {
        "components": [{k: v for k, v in c.items() if k not in ("fr_refs", "nfr_refs")} for c in arch.get("components", [])],
        "data_model": arch.get("data_model", []),
        "endpoints": [{k: v for k, v in e.items() if k not in ("fr_refs", "need_refs", "id")} for e in arch.get("endpoints", [])],
        "deployment": arch.get("deployment", {}),
        "decisions": [{k: d.get(k) for k in ("id", "title") if k in d} for d in arch.get("decisions", [])],
    }


def _diff(old: dict[str, dict], new: dict[str, dict], fields: tuple[str, ...]) -> dict[str, list[str]]:
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted(k for k in set(old) & set(new) if any(old[k].get(f) != new[k].get(f) for f in fields))
    unchanged = sorted(set(old) & set(new) - set(changed))
    return {"added": added, "changed": changed, "removed": removed, "unchanged": unchanged}


def layout_name(arch: dict[str, Any] | None) -> str:
    """The name of the repository layout an architecture was designed with (the default for one from before layouts)."""
    return str(L.of(arch).get("name") or L.DEFAULT)


def architecture_delta(current: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    if not current:
        ids = [c["id"] for c in new["components"]]
        return {"baseline": False, "components": {"added": ids, "changed": [], "removed": [], "unchanged": []},
                "endpoints": {}, "tables": {}, "affected_components": ids, "no_change": False, "layout_changed": False,
                "layout": {"from": None, "to": layout_name(new)}}
    layouts = {"from": layout_name(current), "to": layout_name(new)}
    layout_changed = layouts["from"] != layouts["to"]
    comps = _diff({c["id"]: c for c in current["components"]}, {c["id"]: c for c in new["components"]}, COMPONENT_FIELDS)
    eps_old = {f"{e['method']} {e['path']}": e for e in current.get("endpoints", [])}
    eps_new = {f"{e['method']} {e['path']}": e for e in new["endpoints"]}
    eps = _diff(eps_old, eps_new, ENDPOINT_FIELDS)
    tables = _diff({t["table"]: t for t in current.get("data_model", [])}, {t["table"]: t for t in new["data_model"]}, ("fields",))
    affected = set(comps["added"]) | set(comps["changed"])
    affected |= {c["id"] for c in new["components"] if c.get("fr_refs")}
    affected |= {eps_new[k]["component_id"] for k in eps["added"] + eps["changed"]}
    if tables["added"] or tables["changed"]:
        affected |= {c["id"] for c in new["components"] if c["kind"] == "backend" and c["id"] in affected} or \
            {c["id"] for c in new["components"] if c["kind"] == "backend"}
    known = {c["id"] for c in new["components"]}
    affected &= known
    return {"baseline": True, "components": comps, "endpoints": eps, "tables": tables, "affected_components": sorted(affected),
            "no_change": not affected and not comps["removed"] and not layout_changed, "layout_changed": layout_changed,
            "layout": layouts}


def delta_summary(delta: dict[str, Any]) -> str:
    if not delta.get("baseline"):
        return "no current architecture in memory: everything is new"
    c, e, t = delta["components"], delta["endpoints"], delta["tables"]
    if delta["no_change"]:
        return "no change to the architecture (confirm at the gate that nothing was missed)"
    moved = (f"; the repository layout changed from {delta['layout']['from']} to {delta['layout']['to']} (check every module path)"
             if delta.get("layout_changed") else "")
    return (f"delta: components +{len(c['added'])} ~{len(c['changed'])} -{len(c['removed'])}, endpoints +{len(e['added'])} "
            f"~{len(e['changed'])} -{len(e['removed'])}, tables +{len(t['added'])} ~{len(t['changed'])}; build only "
            f"{', '.join(delta['affected_components'])}{moved}")
