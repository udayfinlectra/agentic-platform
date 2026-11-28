"""Deterministic URS checks C01–C12 (blueprint §7.1). Pure functions; no LLM.

C01 contract       URS matches contracts/urs.schema.json
C02 identity       title and summary are present
C03 actors         at least one actor; actor ids unique; requirements only reference known actors
C04 scope          scope.in is not empty
C05 functional     at least one functional requirement
C06 ids            requirement ids unique and sequential (URS-001, URS-002, …)
C07 shall          every statement contains "shall"
C08 vague words    no vague words in statements (fast, easy, user-friendly, TBD, …)
C09 measurable     every non-functional statement has a number, a named standard or a yes/no condition word
C10 completeness   every requirement has a rationale and an acceptance hint
C11 questions      open question ids unique (OQ-###) and each says why it matters
C12 duplicates     no two requirements with the same statement
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .contracts import check_contract

VAGUE = ("fast", "quick", "easy", "easily", "user-friendly", "user friendly", "intuitive", "appropriate", "appropriately",
         "flexible", "robust", "seamless", "efficient", "as needed", "as required", "etc", "and so on", "tbd", "tbc",
         "state of the art", "best possible", "minimal", "sufficient", "adequate")
STANDARDS = re.compile(r"\b(ASVS|WCAG|ISO|IEC|GDPR|HIPAA|PCI|SOC ?2|OWASP|NIST|RFC|TLS)\b", re.IGNORECASE)
NUMBER = re.compile(r"\d")
CONDITION = re.compile(r"\b(only|never|always|must not|shall not|every|all|each|no )\b", re.IGNORECASE)


def _ref(r: dict[str, Any]) -> str:
    """How a check names a requirement: its id AND its words. The ids are assigned by the platform after the agents answer,
    so feedback that gave only the id ("URS-018") left the agent unable to find the statement it had to fix."""
    text = " ".join(r.get("statement", "").split())
    return f'{r["id"]} "{text[:110]}{"…" if len(text) > 110 else ""}"'


@dataclass(frozen=True)
class CheckResult:
    id: str
    name: str
    ok: bool
    problems: tuple[str, ...] = ()


def _words(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9 -]+", " ", text.lower()) + " "


def check_urs(urs: dict[str, Any]) -> list[CheckResult]:
    results: list[CheckResult] = []

    def add(cid: str, name: str, problems: list[str]) -> None:
        results.append(CheckResult(cid, name, not problems, tuple(problems)))

    contract = check_contract("urs", urs)
    add("C01", "contract", list(contract.errors))
    if not contract.ok:  # later checks assume the shape
        return results

    reqs = urs["requirements"]
    add("C02", "identity", [f"{f} is empty" for f in ("title", "summary") if not urs[f].strip()])

    actor_ids = [a["id"] for a in urs["actors"]]
    problems = [] if actor_ids else ["no actors"]
    problems += [f"duplicate actor id {a}" for a in sorted({a for a in actor_ids if actor_ids.count(a) > 1})]
    problems += [f"{_ref(r)} references unknown actor {a}" for r in reqs for a in r["actor_ids"] if a not in actor_ids]
    add("C03", "actors", problems)

    add("C04", "scope", [] if urs["scope"]["in"] else ["scope.in is empty"])
    add("C05", "functional", [] if any(r["type"] == "functional" for r in reqs) else ["no functional requirement"])

    expected = [f"URS-{i:03d}" for i in range(1, len(reqs) + 1)]
    ids = [r["id"] for r in reqs]
    add("C06", "ids", [] if ids == expected else [f"ids must be {expected[:3]}…, got {ids[:5]}…"])

    add("C07", "shall", [f"{_ref(r)} has no 'shall'" for r in reqs if "shall" not in r["statement"].lower()])

    vague = []
    for r in reqs:
        text = _words(r["statement"])
        hits = sorted({w for w in VAGUE if f" {w} " in text})
        if hits:
            vague.append(f"{_ref(r)} uses vague words: {', '.join(hits)}")
    add("C08", "vague words", vague)

    add("C09", "measurable", [
        f"{_ref(r)} (non-functional) has no number, standard or clear condition; add a number with a unit, a named "
        "standard (e.g. OWASP ASVS, WCAG 2.2 AA) or a yes/no condition (only / never / every / all / no ...)"
        for r in reqs if r["type"] == "non_functional"
        and not (NUMBER.search(r["statement"]) or STANDARDS.search(r["statement"]) or CONDITION.search(r["statement"]))
    ])

    add("C10", "completeness", [f"{_ref(r)} is missing {f}" for r in reqs for f in ("rationale", "acceptance_hint")
                                if not r[f].strip()])

    oq_ids = [q["id"] for q in urs["open_questions"]]
    problems = [f"duplicate open question id {q}" for q in sorted({q for q in oq_ids if oq_ids.count(q) > 1})]
    problems += [f"{q['id']} does not say why it matters" for q in urs["open_questions"] if not q["why_it_matters"].strip()]
    add("C11", "questions", problems)

    seen: dict[str, str] = {}
    dupes = []
    for r in reqs:
        key = re.sub(r"\W+", " ", r["statement"].lower()).strip()
        if key in seen:
            dupes.append(f"{_ref(r)} duplicates {seen[key]}")
        seen.setdefault(key, r["id"])
    add("C12", "duplicates", dupes)
    return results


def failures(results: list[CheckResult]) -> list[str]:
    return [f"{r.id} {r.name}: {p}" for r in results if not r.ok for p in r.problems]
