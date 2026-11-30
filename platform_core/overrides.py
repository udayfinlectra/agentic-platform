"""Stack & skills review (stage S3b, gate G-STACK): the person sees the approved stack and every skill the later agents use,
and can change them before they are used.

- Stack choices (patterns/stack_options.yaml): radio groups (UI, backend, API, database, sign-in) and checkbox groups
  (integrations, extra tests). A choice sets a line of the run's stack and adds notes to the skills it affects.
- SKILL.md text can be edited directly.
- Scope "run" (default): written under runs/<id>/overrides/ and used only by this run (skills.use_overlay).
  Scope "catalog": written to skills/<name>/SKILL.md with the skill's patch version bumped and every agent pin updated.
- Every change is appended to runs/<id>/overrides/edits.jsonl (who, when, what, fingerprints before and after).
- The run's repository layout (platform_core.layout, resolved when the run starts) is shown with the stack, read only:
  choosing stack options never changes it.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
STACK_FILE = ROOT / "patterns" / "stack.yaml"
OPTIONS_FILE = ROOT / "patterns" / "stack_options.yaml"
NOTES_HEADER = "\n\n## Stack choices for this run (G-STACK)\n\n"
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
MAX_TEXT = 60_000
REVIEW_AGENTS = {  # which agents use which skills, by stage (S2 / S3 run before G-STACK: their domain notes apply from the start)
    "S2 URS": ["a01-urs-author", "a02-urs-validator"], "S3 Requirements": ["a03-requirements"],
    "S4 Architecture": ["a18-architect"], "S5 Plan": ["a00-planner"],
    "Build": ["a04-ux", "a05-backend", "a06-middleware", "a07-ui", "a09-test", "a19-integration"],
    "Delivery": ["a08-code-review", "a10-devops"], "Release": ["w5-infra", "w6-cicd"],
}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def overlay_dir(store) -> Path:
    return store.path / "overrides"


AUTO, OTHER = "auto", "other"
OTHER_MAX = 300
AUTO_DECIDES = {  # groups where Auto lets the agents decide (they write the requirements); elsewhere Auto takes the recommended option
    "domain": ("business domain decided by the agents from the need",
               ("Business domain: not given by the reviewer. Identify the industry from the need and apply its usual actors, rules, "
               "regulations and data protection; state the domain you assumed as an assumption the product owner can correct.")),
    "compliance": ("regulations identified by the agents from the need, the domain and where the users are",
                   ("Compliance: not given by the reviewer. Identify which regulations apply from the need, the business domain and "
                   "where the users are (for example GDPR, DPDP, HIPAA, PCI DSS, SOC 2); write each as a requirement with the reason, "
                   "and add an open question when it is not clear.")),
    "integrations": ("integrations decided by the agents from the requirements",
                     ("Integrations: not fixed by the reviewer. Add an integration only where a requirement needs an external service, "
                     "and say which provider category fits; the provider itself is approved at G-ARCH.")),
    "testing": ("extra test types decided by the agents from the requirements",
                ("Extra tests: not fixed by the reviewer. Add the test types the requirements justify (end-to-end for key journeys, "
                "accessibility for user-facing screens, load tests for performance targets).")),
    "cache": ("cache or background jobs only where the requirements need them",
              ("Cache / queue: not fixed by the reviewer. Add a cache or background jobs only when a requirement (performance, slow "
              "work) needs it, and record why.")),
}


APP_TYPE = "app_type"
APP_TYPE_FOR_OTHER = "web"  # an application type described under "Other" is shown the web groups


def options() -> dict[str, Any]:
    """The option groups, each with "Auto: let the agents decide" first (unless the group says no_auto) and "Other (describe)"
    (a text box) last."""
    data = yaml.safe_load(OPTIONS_FILE.read_text(encoding="utf-8"))
    for g in data["groups"]:
        default = next((o for o in g["options"] if o["key"] == g.get("default")), None)
        if g["key"] in AUTO_DECIDES or default is None:
            auto_label = "Auto: let the agents decide"
        else:
            auto_label = f"Auto: recommended ({default['label']})"
        auto = [] if g.get("no_auto") else [{"key": AUTO, "label": auto_label, "support": "full", "synthetic": True}]
        g["options"] = [*auto, *g["options"],
                        {"key": OTHER, "label": "Other (describe)", "support": g.get("other_support", "experimental"),
                         "synthetic": True, "needs_text": True}]
    return data


def app_type_of(choices: dict[str, Any], groups: list[dict[str, Any]] | None = None) -> str:
    """The application type the other groups are shown for."""
    groups = groups if groups is not None else options()["groups"]
    default = next((g.get("default") for g in groups if g["key"] == APP_TYPE), APP_TYPE_FOR_OTHER)
    app = choices.get(APP_TYPE) or default
    return APP_TYPE_FOR_OTHER if app == OTHER else app


def visible(item: dict[str, Any], app_type: str) -> bool:
    """A group or option with when: {app_type: [...]} is offered only for those application types."""
    apps = (item.get("when") or {}).get(APP_TYPE)
    return not apps or app_type in apps


def offered(group: dict[str, Any], app_type: str) -> list[dict[str, Any]]:
    """The options of a group shown for this application type."""
    return [o for o in group["options"] if visible(o, app_type)]


def _resolve(group: dict[str, Any], key: str, other_text: str) -> dict[str, Any]:
    """The concrete option a choice stands for (Auto and Other are turned into a stack line and skill notes)."""
    real = {o["key"]: o for o in group["options"] if not o.get("synthetic")}
    targets = group.get("other_skills") or []
    if key == AUTO:
        if group["key"] in AUTO_DECIDES:
            stack, note = AUTO_DECIDES[group["key"]]
            return {"key": AUTO, "label": "Auto (decided by the agents)", "stack": stack, "support": "full",
                    "skill_notes": {s: note for s in targets}}
        default = real[group["default"]] if group["type"] == "radio" else None
        if default is None:
            return {"key": AUTO, "label": "Auto", "stack": f"{group['label']}: decided by the agents", "support": "full",
                    "skill_notes": {}}
        notes = dict(default.get("skill_notes") or {})
        notes["solution-architecture"] = (f"{group['label']}: the reviewer let the platform choose; {default['label']} is used. If the "
                                          "requirements clearly need another supported option, record it as a decision so the "
                                          "reviewer can change it at G-STACK.")
        return {**default, "key": AUTO, "label": f"Auto ({default['label']})", "skill_notes": notes}
    if key == OTHER:
        text = " ".join(str(other_text or "").split())
        if not text:
            raise ValueError(f"{group['label']}: describe the 'Other' choice in its text box")
        if len(text) > OTHER_MAX:
            raise ValueError(f"{group['label']}: keep the 'Other' description under {OTHER_MAX} characters")
        return {"key": OTHER, "label": f"Other: {text}", "stack": text, "support": group.get("other_support", "experimental"),
                "skill_notes": {s: f"Use {text} (given by the reviewer; follow its usual conventions)." for s in targets}}
    return real[key]


def _agents_of() -> dict[str, list[str]]:
    users: dict[str, list[str]] = {}
    for f in sorted((ROOT / "agents").glob("*/skills.yaml")):
        for s in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("skills", []):
            users.setdefault(s["name"], []).append(f.parent.name)
    return users


def _audit(store, entry: dict[str, Any]) -> None:
    path = overlay_dir(store) / "edits.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": _now(), **entry}, ensure_ascii=False) + "\n")


# ---- reading ------------------------------------------------------------------------------------


def current_choices(store) -> dict[str, Any]:
    """Saved choices, with the default for any group added to the options file after they were saved."""
    defaults = {g["key"]: g.get("default") for g in options()["groups"]}
    saved = overlay_dir(store) / "choices.json"
    if saved.exists():
        return {**defaults, **json.loads(saved.read_text(encoding="utf-8"))}
    return defaults


def current_stack(store) -> dict[str, Any]:
    path = overlay_dir(store) / "stack.yaml"
    return yaml.safe_load((path if path.exists() else STACK_FILE).read_text(encoding="utf-8"))


def skill_text(store, name: str) -> tuple[str, bool]:
    edited = overlay_dir(store) / "skills" / name / "SKILL.md"
    if edited.exists():
        return edited.read_text(encoding="utf-8"), True
    return (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8"), False


def layout_view(store) -> dict[str, Any]:
    """The run's repository layout as G-STACK shows it (read only: it is resolved when the run starts, platform_core.layout):
    its name, label, where it came from and the code folder pattern of each kind of component."""
    from .layout import run_layout, summary

    layout = run_layout(store)
    source = layout.get("source") or ""
    if not source:  # the approved architecture's copy has no source: the one saved when the run started says it
        saved = overlay_dir(store) / "layout.yaml"
        source = (yaml.safe_load(saved.read_text(encoding="utf-8")) or {}).get("source", "") if saved.exists() else ""
    source = source or "the platform default"
    code = {kind: [v["code"] for v in variants] for kind, variants in (layout.get("components") or {}).items() if variants}
    return {"name": layout.get("name", ""), "label": layout.get("label") or layout.get("name", ""), "source": source, "code": code,
            "summary": summary(layout, source)}


def listing(store) -> dict[str, Any]:
    """Everything the Stack & skills page shows."""
    users = _agents_of()
    skills = []
    for folder in sorted((ROOT / "skills").iterdir()):
        if not (folder / "skill.yaml").exists():
            continue
        meta = yaml.safe_load((folder / "skill.yaml").read_text(encoding="utf-8"))
        text, edited = skill_text(store, folder.name)
        stages = [stage for stage, agents in REVIEW_AGENTS.items() if set(agents) & set(users.get(folder.name, []))]
        skills.append({"name": folder.name, "version": str(meta["version"]), "contract": meta.get("output_contract"),
                       "agents": users.get(folder.name, []), "stages": stages, "edited": edited, "text": text, "sha": _sha(text)[:12]})
    return {"run_id": store.run_id, "stack": current_stack(store), "stack_edited": (overlay_dir(store) / "stack.yaml").exists(),
            "options": options()["groups"], "choices": current_choices(store), "skills": skills, "layout": layout_view(store)}


# ---- changing -----------------------------------------------------------------------------------


def apply_choices(store, choices: dict[str, Any], reviewer: str) -> dict[str, Any]:
    """Radio / checkbox choices -> the run's stack.yaml and the notes appended to the affected skills (this run only)."""
    every = options()["groups"]
    app = app_type_of(choices, every)
    groups = {g["key"]: g for g in every if visible(g, app)}  # groups for another application type are ignored
    hidden = [g["key"] for g in every if g["key"] not in groups]
    clean: dict[str, Any] = {}
    others = {k: " ".join(str(v or "").split()) for k, v in (choices.get(OTHER) or {}).items()}
    for key, group in groups.items():
        allowed = {o["key"] for o in offered(group, app)}
        value = choices.get(key, group.get("default"))
        if group["type"] == "radio":
            if value not in allowed:
                raise ValueError(f"{group['label']}: {value!r} is not one of {sorted(allowed)} (the choices offered for this "
                                 "application type)")
            clean[key] = value
        else:
            values = list(value or [])
            bad = [v for v in values if v not in allowed]
            if bad:
                raise ValueError(f"{group['label']}: {bad} not offered for this application type")
            clean[key] = values
    used_other = {k: others.get(k, "") for k in groups
                  if (clean[k] == OTHER if groups[k]["type"] == "radio" else OTHER in clean[k])}
    if used_other:
        clean[OTHER] = used_other
    stack = yaml.safe_load(STACK_FILE.read_text(encoding="utf-8"))
    for key in hidden:  # e.g. a desktop app has no web frontend or container runtime from the base stack
        stack.pop(key, None)
    notes: dict[str, list[str]] = {}
    picked, experimental = [], []
    resolved: dict[str, list[dict[str, Any]]] = {}
    for key, group in groups.items():
        picks = {clean[key]} if group["type"] == "radio" else set(clean[key])
        chosen = [o["key"] for o in group["options"] if o["key"] in picks]  # file order, whatever order they were clicked in
        lines = []
        resolved[key] = [_resolve(group, k, others.get(key, "")) for k in chosen]
        for opt in resolved[key]:
            lines.append(opt["stack"])
            picked.append(f"{group['label']}: {opt['label']}")
            if opt.get("support") == "experimental":
                experimental.append(f"{group['label']}: {opt['label']}")
            for skill, note in (opt.get("skill_notes") or {}).items():
                notes.setdefault(skill, []).append(f"- {group['label']} ({opt['label']}): {note}")
        if group["type"] == "radio":
            stack[key] = lines[0]
        elif lines:
            stack[key] = lines
    backend, database = (resolved.get("backend") or [{}])[0], (resolved.get("database") or [{}])[0]
    if database.get("no_sql") and backend.get("sql_layer") and isinstance(stack.get("backend"), str):
        # files or a document store: the backend line must not still ask for an ORM and SQL migrations
        stack["backend"] = (stack["backend"].replace(backend["sql_layer"], "")
                            + "; no SQL ORM or migrations: data access follows the database choice")
    stack["name"] = "custom-" + "-".join(str(clean[k]) for k in groups if groups[k]["type"] == "radio" and k != "domain")  # technology only
    base = overlay_dir(store)
    base.mkdir(parents=True, exist_ok=True)
    before = (base / "stack.yaml").read_text(encoding="utf-8") if (base / "stack.yaml").exists() else STACK_FILE.read_text(encoding="utf-8")
    after = yaml.safe_dump(stack, sort_keys=False, allow_unicode=True)
    (base / "stack.yaml").write_text(after, encoding="utf-8")
    (base / "choices.json").write_text(json.dumps(clean, indent=2), encoding="utf-8")
    (base / "experimental.json").write_text(json.dumps(experimental), encoding="utf-8")
    changed = []
    for name in {*notes, *_noted_skills(store)}:  # rewrite notes; a skill whose notes went away gets its catalog text back
        text, _ = skill_text(store, name)
        own = text.split(NOTES_HEADER)[0]
        target = base / "skills" / name / "SKILL.md"
        if name in notes:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(own.rstrip() + NOTES_HEADER + "\n".join(notes[name]) + "\n", encoding="utf-8")
            changed.append(name)
        elif target.exists():
            catalog = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            if own.strip() == catalog.strip():
                target.unlink()
            else:
                target.write_text(own.rstrip() + "\n", encoding="utf-8")
            changed.append(name)
    _audit(store, {"kind": "choices", "reviewer": reviewer, "choices": clean, "stack_before": _sha(before)[:12],
                   "stack_after": _sha(after)[:12], "skills_changed": sorted(changed)})
    return {"stack": stack, "choices": clean, "skills_changed": sorted(changed), "picked": picked, "experimental": experimental}


def experimental_choices(store) -> list[str]:
    path = overlay_dir(store) / "experimental.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _noted_skills(store) -> list[str]:
    root = overlay_dir(store) / "skills"
    return [p.parent.name for p in root.glob("*/SKILL.md") if NOTES_HEADER in p.read_text(encoding="utf-8")] if root.exists() else []


def save_skill(store, name: str, text: str, reviewer: str, scope: str = "run") -> dict[str, Any]:
    if not NAME.match(name) or not (ROOT / "skills" / name / "skill.yaml").exists():
        raise ValueError(f"unknown skill {name!r}")
    text = text.replace("\r\n", "\n").strip()
    if not text or len(text) > MAX_TEXT:
        raise ValueError(f"the skill text must be between 1 and {MAX_TEXT} characters")
    if not reviewer.strip():
        raise ValueError("reviewer is required")
    before, _ = skill_text(store, name)
    if scope == "run":
        target = overlay_dir(store) / "skills" / name / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
        result = {"name": name, "scope": "run", "path": str(target)}
    elif scope == "catalog":
        result = {"name": name, "scope": "catalog", **_save_to_catalog(name, text.split(NOTES_HEADER)[0])}
        edited = overlay_dir(store) / "skills" / name / "SKILL.md"
        if edited.exists():  # the catalog now holds the reviewed text; keep only this run's stack notes, if any
            notes = text.split(NOTES_HEADER)[1] if NOTES_HEADER in text else ""
            if notes:
                edited.write_text(text.split(NOTES_HEADER)[0].rstrip() + NOTES_HEADER + notes, encoding="utf-8")
            else:
                edited.unlink()
    else:
        raise ValueError("scope must be 'run' or 'catalog'")
    _audit(store, {"kind": "skill", "skill": name, "scope": scope, "reviewer": reviewer.strip(), "before": _sha(before)[:12],
                   "after": _sha(text)[:12]})
    return result


def _save_to_catalog(name: str, text: str) -> dict[str, Any]:
    folder = ROOT / "skills" / name
    (folder / "SKILL.md").write_text(text.rstrip() + "\n", encoding="utf-8", newline="\n")
    meta_path = folder / "skill.yaml"
    meta = meta_path.read_text(encoding="utf-8")
    old = re.search(r"^version:\s*(\d+)\.(\d+)\.(\d+)", meta, re.MULTILINE)
    new_version = f"{old.group(1)}.{old.group(2)}.{int(old.group(3)) + 1}"
    meta_path.write_text(meta.replace(old.group(0), f"version: {new_version}", 1), encoding="utf-8", newline="\n")
    pinned = []
    for agent in sorted((ROOT / "agents").glob("*/skills.yaml")):
        content = agent.read_text(encoding="utf-8")
        updated = re.sub(rf"(\{{name: {re.escape(name)}, version: )[^}}]+(\}})", rf"\g<1>{new_version}\g<2>", content)
        if updated != content:
            agent.write_text(updated, encoding="utf-8", newline="\n")
            pinned.append(agent.parent.name)
    return {"version": new_version, "agents_updated": pinned}


def revert_skill(store, name: str, reviewer: str) -> bool:
    target = overlay_dir(store) / "skills" / name / "SKILL.md"
    if not target.exists():
        return False
    before = target.read_text(encoding="utf-8")
    target.unlink()
    _audit(store, {"kind": "revert", "skill": name, "reviewer": reviewer, "before": _sha(before)[:12]})
    return True


def edits(store) -> list[dict[str, Any]]:
    path = overlay_dir(store) / "edits.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []


# ---- stage S3b and its gate -----------------------------------------------------------------------


def snapshot(store) -> dict[str, Any]:
    data = listing(store)
    layout = data["layout"]
    return {"stack": data["stack"], "stack_edited": data["stack_edited"], "choices": data["choices"],
            "skills": [{"name": s["name"], "version": s["version"], "edited": s["edited"], "sha": s["sha"]} for s in data["skills"]
                       if s["stages"]],
            "layout": {k: layout[k] for k in ("name", "source", "code")},
            "edits": len(edits(store))}


def review_markdown(store, inbox_url: str = "http://127.0.0.1:7870") -> str:
    data = listing(store)
    stack = data["stack"]
    lines = ["# Stack & skills", "", (f"Edit before approving: {inbox_url}/skills?run={store.run_id} (radio buttons for the stack, "
             "checkboxes for integrations and tests, and the text of every skill)."), "", "| Part | Choice |", "|---|---|"]
    for key in (g["key"] for g in data["options"]):  # options-file order; groups hidden for the application type are not in the stack
        if key in stack:
            value = ", ".join(stack[key]) if isinstance(stack[key], list) else stack[key]
            lines.append(f"| {key} | {value} |")
    lines += ["", ("The business domain and compliance choices shaped the URS and requirements from the start of the run; changing "
              "them here affects the architecture and everything after it.")]
    layout = data["layout"]
    lines += ["", (f"**Repository layout**: {layout['name']} ({layout['source']}). Set when the run started (Run Settings → "
                   "Repository layout, or the repository's own .agentic/layout.yaml) and kept for the whole run; the architect "
                   "places every component in these folders:"), ""]
    lines += [f"- {kind}: {', '.join(f'`{p}`' for p in patterns)}" for kind, patterns in layout["code"].items()]
    risky = experimental_choices(store)
    if risky:
        lines += ["", (f"**Experimental choices**: {'; '.join(risky)}. The agents are instructed for them, but some automated checks "
                  "or the test run (pytest) may not cover them yet.")]
    lines += ["", "| Stage | Skills (version, ✎ = edited for this run) |", "|---|---|"]
    for stage in REVIEW_AGENTS:
        used = [f"{s['name']}@{s['version']}{' ✎' if s['edited'] else ''}" for s in data["skills"] if stage in s["stages"]]
        lines.append(f"| {stage} | {', '.join(used)} |")
    return "\n".join(lines) + "\n"


def stack_executor(store):
    from .scheduler import TaskContext, TaskOutcome

    async def execute(ctx: TaskContext) -> TaskOutcome:
        snap = snapshot(store)
        edited = [s["name"] for s in snap["skills"] if s["edited"]]
        risky = experimental_choices(store)
        return TaskOutcome(artifacts={"stack_and_skills": snap}, summary=(
            f"stack {snap['stack'].get('name')}: UI {snap['stack'].get('frontend', '')[:40]}; database {snap['stack'].get('database', '')[:30]}; "
            f"repository layout {snap['layout']['name']}; "
            f"{len(snap['skills'])} skills for the next stages" + (f"; edited for this run: {', '.join(edited)}" if edited else "")
            + (f"; EXPERIMENTAL: {'; '.join(risky)}" if risky else "")))
    return execute


def finalize_on_approval(store):
    """G-STACK: freeze what was approved, including edits made between the request and the approval."""
    def finalize(stage: str, decision) -> None:
        if stage != "S3b" or decision is None:
            return
        store.write_artifact("stack_and_skills_approved", {**snapshot(store), "approved_by": decision.reviewer})
        docs = store.path / "docs"
        docs.mkdir(exist_ok=True)
        (docs / "stack-and-skills.md").write_text(review_markdown(store), encoding="utf-8")
    return finalize
