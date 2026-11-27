"""Deterministic requirements checks R01–R10 and the URS -> FR/NFR trace (blueprint §7.2, V6). No LLM.

R01 contract       requirements match contracts/requirements.schema.json
R02 ids            FR-/NFR-/API-/AC- ids unique and sequential
R03 refs exist     every FR/NFR has urs_refs, all of them existing URS ids
R04 coverage       every URS requirement is covered (functional URS by an FR, non-functional by an NFR or FR)
R05 acceptance     every FR has at least one AC; every AC points to an existing FR
R06 gherkin        every AC has non-empty given / when / then, and "then" is not a vague outcome
R07 measurable     every NFR metric has a number or a named standard
R08 api refs       every API need references existing FRs
R09 entities       entity names unique; relation targets exist; attribute names unique per entity
R10 duplicates     no two FRs (or NFRs) with the same statement
"""

from __future__ import annotations

import re
from typing import Any

from .contracts import check_contract
from .urs_checks import NUMBER, STANDARDS, CheckResult

VAGUE_THEN = ("works correctly", "works as expected", "as expected", "is successful", "succeeds", "is handled")


def build_trace(urs: dict[str, Any], requirements: dict[str, Any]) -> dict[str, list[str]]:
    trace: dict[str, list[str]] = {r["id"]: [] for r in urs["requirements"]}
    for item in [*requirements["functional"], *requirements["non_functional"]]:
        for ref in item["urs_refs"]:
            if ref in trace:
                trace[ref].append(item["id"])
    return trace


def _sequential(items: list[dict[str, Any]], prefix: str) -> list[str]:
    ids = [i["id"] for i in items]
    expected = [f"{prefix}-{n:03d}" for n in range(1, len(ids) + 1)]
    return [] if ids == expected else [f"{prefix} ids must be {expected[:3]}…, got {ids[:4]}…"]


def check_requirements(urs: dict[str, Any], req: dict[str, Any]) -> list[CheckResult]:
    results: list[CheckResult] = []

    def add(cid: str, name: str, problems: list[str]) -> None:
        results.append(CheckResult(cid, name, not problems, tuple(problems)))

    contract = check_contract("requirements", req)
    add("R01", "contract", list(contract.errors))
    if not contract.ok:
        return results

    frs, nfrs, acs, apis = req["functional"], req["non_functional"], req["acceptance_criteria"], req["api_needs"]
    add("R02", "ids", _sequential(frs, "FR") + _sequential(nfrs, "NFR") + _sequential(apis, "API") + _sequential(acs, "AC"))

    urs_ids = {r["id"]: r for r in urs["requirements"]}
    problems = [f"{i['id']} has no urs_refs" for i in [*frs, *nfrs] if not i["urs_refs"]]
    problems += [f"{i['id']} references unknown {ref}" for i in [*frs, *nfrs] for ref in i["urs_refs"] if ref not in urs_ids]
    add("R03", "refs exist", problems)

    covered_by_fr = {ref for f in frs for ref in f["urs_refs"]}
    covered_by_nfr = {ref for n in nfrs for ref in n["urs_refs"]}
    gaps = []
    for uid, item in urs_ids.items():
        if item["type"] == "functional" and uid not in covered_by_fr:
            gaps.append(f"{uid} (functional) is not covered by any FR")
        elif item["type"] == "non_functional" and uid not in covered_by_nfr | covered_by_fr:
            gaps.append(f"{uid} (non-functional) is not covered")
    add("R04", "coverage", gaps)

    fr_ids = {f["id"] for f in frs}
    with_ac = {a["fr_id"] for a in acs}
    problems = [f"{f} has no acceptance criterion" for f in sorted(fr_ids - with_ac)]
    problems += [f"{a['id']} points to unknown {a['fr_id']}" for a in acs if a["fr_id"] not in fr_ids]
    add("R05", "acceptance", problems)

    problems = [f"{a['id']} has an empty {part}" for a in acs for part in ("given", "when", "then") if not a[part].strip()]
    problems += [f"{a['id']} 'then' is vague: {a['then']!r}" for a in acs
                 if any(v in a["then"].lower() for v in VAGUE_THEN) and len(a["then"].split()) < 8]
    add("R06", "gherkin", problems)

    add("R07", "measurable", [f"{n['id']} metric has no number or standard: {n['metric']!r}" for n in nfrs
                              if not (NUMBER.search(n["metric"]) or STANDARDS.search(n["metric"]))])

    add("R08", "api refs", [f"{a['id']} references unknown {ref}" for a in apis for ref in a["fr_refs"] if ref not in fr_ids]
        + [f"{a['id']} references no FR" for a in apis if not a["fr_refs"]])

    names = [e["name"] for e in req["data_entities"]]
    problems = [f"duplicate entity {n}" for n in sorted({n for n in names if names.count(n) > 1})]
    for e in req["data_entities"]:
        attrs = [a["name"] for a in e["attributes"]]
        problems += [f"{e['name']} has duplicate attribute {a}" for a in sorted({a for a in attrs if attrs.count(a) > 1})]
        problems += [f"{e['name']} relates to unknown entity {r['target']}" for r in e["relations"] if r["target"] not in names]
    add("R09", "entities", problems)

    dupes = []
    for group in (frs, nfrs):
        seen: dict[str, str] = {}
        for item in group:
            key = re.sub(r"\W+", " ", item["statement"].lower()).strip()
            if key in seen:
                dupes.append(f"{item['id']} duplicates {seen[key]}")
            seen.setdefault(key, item["id"])
    add("R10", "duplicates", dupes)
    return results
