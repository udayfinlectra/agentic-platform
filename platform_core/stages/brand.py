"""S3c Logo and brand (gate G-BRAND), after G-STACK and before the architecture. Run Settings "Logo and brand" chooses:

none    the stage passes through; nothing is written
auto    A22 brand-identity designs 4 concepts (logo, mark, favicon as SVG; palette, typography, tagline), checked by
        governance/brand_checks.py (safe SVG, sizes, contrast) with retries. The run page shows them with a Choose button each
        (POST /api/brand/choose stores the choice in the run state); the person then approves G-BRAND on the canvas, or
        requests changes (4 new concepts with the comment). A decision's data `concept` (v2 API) also works. A choice is
        tied to the concept set it was made on: new concepts clear it, and a choice for another set is ignored.
manual  the person's own files: Run Settings "Brand files location", or the run page's location box (POST /api/brand/location;
        a folder or one file; it wins over Run Settings). The files are checked (types, sizes, safe SVG) and shown; approving
        G-BRAND copies the checked bytes into the run folder (runs/<id>/brand/) and takes them from there.

On approval brand_approved records the choice. At the start of Build, publish_brand() commits the files into the repository's
brand folder (the layout's brand_dir, e.g. frontend/brand/ or apps/web/public/brand/) on the topic branch (every target must
stay inside the repository; manual copies are verified against their sha256) and records brand_published {files, commit} in
the run state. Only then do the UX and UI agents get the brand (palette, fonts, logo paths) in their context.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import shutil
from pathlib import Path
from typing import Any

from governance.brand_checks import IMAGE_TYPES, MAX_FILE, check_concepts, kind_of, manual_files, svg_problems
from governance.urs_checks import failures

from ..scheduler import TaskContext, TaskOutcome
from ..skills import SkillCatalog
from .base import SkillRunner, StageFailed
from .callers import AgentCaller

DESIGNER = "a22-brand"
MODES = ("none", "auto", "manual")
BRAND_COMMIT = "brand: logo and brand of run"
PREVIEW_MAX = 400_000
RUN_COPY = "brand"  # runs/<id>/brand/: the manual files' checked bytes, copied at G-BRAND approval
log = logging.getLogger(__name__)


def concept_set_id(concepts: list[dict[str, Any]]) -> str:
    """Fingerprint of a concept set: a Choose made on one set is not applied to another."""
    return hashlib.sha256(json.dumps(concepts, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def current_choice(store, brand: dict[str, Any]) -> dict[str, Any]:
    """The run page's choice, or {} when it was made on another concept set than the current one."""
    choice = store.load_state().get("brand_choice") or {}
    if brand.get("mode") == "auto" and "concept" in choice and choice.get("concept_set") != concept_set_id(brand.get("concepts", [])):
        return {}
    return choice


def mode_of(run: dict[str, Any]) -> str:
    mode = str(run.get("brand_mode") or "none").strip().lower()
    return mode if mode in MODES else "none"


def data_uri(content: str | bytes, suffix: str = ".svg") -> str:
    raw = content.encode("utf-8") if isinstance(content, str) else content
    kind = {".svg": "svg+xml", ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp", ".gif": "gif", ".ico": "x-icon"}
    return f"data:image/{kind.get(suffix.lower(), 'png')};base64,{base64.b64encode(raw).decode('ascii')}"


class BrandStage(SkillRunner):
    def __init__(self, caller: AgentCaller, catalog: SkillCatalog | None = None, max_attempts: int = 2):
        super().__init__(caller, catalog)
        self._max_attempts = max_attempts

    async def concepts(self, product: dict[str, Any], feedback: str | None, run_id: str | None,
                       calls: list[str]) -> tuple[dict[str, Any], float, int]:
        base = f"<product>\n{json.dumps(product, ensure_ascii=False, indent=1)}\n</product>"
        cost, problems = 0.0, feedback
        for attempt in range(1, self._max_attempts + 1):
            user = base + (f"\n\n<review_feedback>\n{problems}\n</review_feedback>" if problems else "")
            data, c = await self.run_skill(DESIGNER, "brand-identity", user, run_id, calls)
            cost += c
            failed = failures(check_concepts(data))
            if not failed:
                return data, cost, attempt
            problems = ((f"Reviewer: {feedback}\n\n" if feedback else "")
                        + "The automated brand checks failed; fix these and return all four concepts again:\n- " + "\n- ".join(failed))
        error = StageFailed(f"Brand concepts not accepted after {self._max_attempts} attempts (E2). Last problems:\n{problems}")
        error.cost_usd = round(cost, 6)
        raise error


def product_of(store) -> dict[str, Any]:
    def read(name):
        try:
            return store.read_artifact(name)
        except FileNotFoundError:
            return {}
    urs, req = read("urs_approved"), read("requirements_approved")
    return {"name": urs.get("title") or store.load_state().get("need", "")[:60], "summary": urs.get("summary", ""),
            "actors": [a.get("name", a) if isinstance(a, dict) else a for a in urs.get("actors", [])],
            "requirements": [f.get("statement", "") for f in req.get("functional", [])][:25],
            "need": store.load_state().get("need", "")}


def manual_report(location: str) -> dict[str, Any]:
    files, problems = manual_files(location) if str(location or "").strip() else ([], [])
    root = Path(str(location).strip().strip('"')) if location else None
    listed, previews = [], []
    for f in files:
        rel = f.name if root is None or root.is_file() else f.relative_to(root).as_posix()
        if problems:  # not usable as it is: list the files without reading them
            listed.append({"name": rel, "size": f.stat().st_size, "kind": kind_of(f)})
            continue
        raw = f.read_bytes()
        listed.append({"name": rel, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "kind": kind_of(f)})
        if f.suffix.lower() in IMAGE_TYPES and len(raw) <= PREVIEW_MAX and len(previews) < 8:
            previews.append({"name": rel, "src": data_uri(raw, f.suffix)})
    return {"mode": "manual", "location": str(location or ""), "files": listed, "previews": previews, "problems": problems,
            "documents": [f["name"] for f in listed if f["kind"] == "document"], "needs_location": not str(location or "").strip()}


def _manual_location(store, run: dict[str, Any]) -> str:
    """The location chosen on the run page (location box) wins over Run Settings."""
    return str((store.load_state().get("brand_choice") or {}).get("location") or run.get("brand_location") or "")


def brand_executor(stage: BrandStage, store, run: dict[str, Any]):
    async def execute(ctx: TaskContext) -> TaskOutcome:
        mode = mode_of(run)
        if mode == "none":
            return TaskOutcome(artifacts={"brand": {"mode": "none"}}, summary="Logo and brand: not part of this run (Run Settings: None)")
        if mode == "manual":
            report = manual_report(_manual_location(store, run))
            if report["needs_location"]:
                text = ("Logo and brand: your own files. Enter their folder or file path on the run page (Outputs → S3c Logo & "
                        "brand → location box), then Approve G-BRAND here; they are checked and committed to the repository.")
            elif report["problems"]:
                text = (f"Logo and brand from {report['location']}: {len(report['files'])} file(s), problems: "
                        + "; ".join(report["problems"]) + ". Fix the files or enter another location on the run page (S3c).")
            else:
                text = f"Logo and brand from {report['location']}: {len(report['files'])} file(s) checked: " + ", ".join(
                    f["name"] for f in report["files"][:12])
                if report["documents"]:
                    text += (". Documents that will also be committed to the brand folder (check they hold nothing private): "
                             + ", ".join(report["documents"][:12]))
            return TaskOutcome(artifacts={"brand": report}, summary=text)
        try:
            previous = store.read_artifact("brand")
        except FileNotFoundError:
            previous = {}
        if previous.get("mode") == "auto" and previous.get("concepts") and not ctx.feedback:  # rerun: keep what was paid for
            data, cost, calls = {"concepts": previous["concepts"]}, 0.0, previous.get("calls", [])
        else:
            calls = []
            data, cost, _ = await stage.concepts(product_of(store), ctx.feedback, ctx.run_id, calls)
            store.update_state(brand_choice=None)  # a Choose made on the old concepts does not carry over to the new ones
        brand = {"mode": "auto", "concepts": data["concepts"], "calls": calls}
        lines = [f"{i}. {c['name']}: {c['idea']} — \"{c['tagline']}\"" for i, c in enumerate(data["concepts"], 1)]
        return TaskOutcome(cost_usd=round(cost, 6), artifacts={"brand": brand}, summary=(
            "Logo and brand: 4 concepts. Choose one on the run page (Outputs → S3c Logo & brand → Choose), then Approve G-BRAND "
            "here; Request Changes with a comment designs 4 new ones.\n" + "\n".join(lines)))
    return execute


def gate_data(brand: dict[str, Any]) -> dict[str, Any]:
    """What the G-BRAND card shows: the concepts with previews, or the manual files, and the fields it asks for."""
    if brand.get("mode") == "auto":
        return {"brand_mode": "auto", "concepts": [
            {"n": i, "name": c["name"], "idea": c["idea"], "tagline": c["tagline"], "palette": c["palette"],
             "logo": data_uri(c["logo_svg"]), "mark": data_uri(c["mark_svg"]), "favicon": data_uri(c["favicon_svg"])}
            for i, c in enumerate(brand.get("concepts", []), 1)]}
    if brand.get("mode") == "manual":
        return {"brand_mode": "manual", "brand_location": brand.get("location", ""), "files": brand.get("files", []),
                "previews": brand.get("previews", []), "problems": brand.get("problems", []), "documents": brand.get("documents", [])}
    return {"brand_mode": "none"}


def concept_files(concept: dict[str, Any], product: str) -> list[dict[str, str]]:
    css = [":root {"] + [f"  --brand-{p['role']}: {p['hex']};" for p in concept["palette"]]
    css += [f"  --brand-font-heading: {concept['typography']['heading']};", f"  --brand-font-body: {concept['typography']['body']};", "}"]
    md = [f"# {product}: brand", "", f"**{concept['name']}**: {concept['idea']}", "", f"Tagline: {concept['tagline']}", "",
          "| Role | Color | Name |", "|---|---|---|", *(f"| {p['role']} | `{p['hex']}` | {p['name']} |" for p in concept["palette"]), "",
          f"Headings: `{concept['typography']['heading']}`  ", f"Body: `{concept['typography']['body']}`", "",
          "Files: `logo.svg` (mark and wordmark), `logo-mark.svg`, `favicon.svg`, `tokens.css` (CSS variables), `brand.json`.", "",
          concept["rationale"], ""]
    meta = {k: concept[k] for k in ("name", "idea", "tagline", "palette", "typography")}
    return [{"path": "logo.svg", "content": concept["logo_svg"]}, {"path": "logo-mark.svg", "content": concept["mark_svg"]},
            {"path": "favicon.svg", "content": concept["favicon_svg"]}, {"path": "tokens.css", "content": "\n".join(css) + "\n"},
            {"path": "brand.md", "content": "\n".join(md)}, {"path": "brand.json", "content": json.dumps(meta, indent=2) + "\n"}]


def copy_manual_files(store, location: str, files: list[Path]) -> list[dict[str, str]]:
    """Copy the checked bytes of the manual files into runs/<id>/brand/; Build publishes from this copy, not the source."""
    root = Path(location.strip().strip('"'))
    folder = store.path / RUN_COPY
    shutil.rmtree(folder, ignore_errors=True)
    out = []
    for f in files:
        rel = f.name if root.is_file() else f.relative_to(root).as_posix()
        raw = f.read_bytes()  # read once: these bytes are checked again, hashed and copied
        if len(raw) > MAX_FILE or (f.suffix.lower() == ".svg" and svg_problems(raw.decode("utf-8", errors="replace"), rel)):
            raise ValueError(f"G-BRAND: {rel} changed while it was checked; check the files again")
        target = (folder / rel).resolve()
        if not target.is_relative_to(folder.resolve()):
            raise ValueError(f"G-BRAND: {rel} is outside the brand location")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        out.append({"path": rel, "copy": f"{RUN_COPY}/{rel}", "source": str(f), "kind": kind_of(f),
                    "sha256": hashlib.sha256(raw).hexdigest()})
    return out


def finalize_on_approval(store):
    """G-BRAND approved: record the chosen concept (auto) or the checked files (manual) as brand_approved."""
    def finalize(stage: str, decision) -> None:
        if stage != "S3c":
            return
        brand = store.read_artifact("brand")
        choice = current_choice(store, brand)  # made on the run page (Choose / location box)
        data = {**choice, **((decision.data if decision is not None else {}) or {})}
        shown = brand
        approved: dict[str, Any] = {"mode": brand.get("mode", "none"), "approved_by": getattr(decision, "reviewer", None)}
        if brand.get("mode") == "auto":
            try:
                n = int(str(data.get("concept") or "").strip())
            except ValueError:
                n = 0
            if not 1 <= n <= len(brand.get("concepts", [])):
                raise ValueError("G-BRAND: no concept chosen. Choose one on the run page (Outputs → S3c Logo & brand → Choose), "
                                 "then run the flow again with the same Run ID and Approve G-BRAND")
            concept = brand["concepts"][n - 1]
            product = product_of(store)["name"]
            approved.update(concept=n, name=concept["name"], tagline=concept["tagline"], palette=concept["palette"],
                            typography=concept["typography"], files=concept_files(concept, product))
        elif brand.get("mode") == "manual":
            location = str(data.get("brand_location") or data.get("location") or brand.get("location") or "").strip()
            files, problems = manual_files(location)
            if problems:
                raise ValueError("G-BRAND: the brand files cannot be used: " + "; ".join(problems))
            approved.update(location=location, files=copy_manual_files(store, location, files))
            shown = manual_report(location)  # the document shows the approved location and files
        store.write_artifact("brand_approved", approved)
        docs = store.path / "docs"
        docs.mkdir(exist_ok=True)
        (docs / "brand.md").write_text(render_markdown(shown, approved), encoding="utf-8")
    return finalize


def render_markdown(brand: dict[str, Any], approved: dict[str, Any] | None = None) -> str:
    """The stage's document (run page and Playground): every concept with its logo, or the manual files."""
    mode = brand.get("mode", "none")
    if mode == "none":
        return "# Logo and brand\n\nNot part of this run (Run Settings: Logo and brand = None)."
    if mode == "manual":
        out = ["# Logo and brand (your files)", "", f"Location: `{brand.get('location') or 'not given yet'}`", ""]
        out += [f"- `{f['name']}` ({f['size'] // 1000} kB)" for f in brand.get("files", []) if f.get("kind") != "document"]
        if brand.get("documents"):
            out += ["", "Documents (also committed to the brand folder; check they hold nothing private):",
                    *(f"- `{name}`" for name in brand["documents"])]
        out += ["", *(f"![{p['name']}]({p['src']})" for p in brand.get("previews", []))]
        if brand.get("problems"):
            out += ["", "**Problems:** " + "; ".join(brand["problems"])]
        return "\n".join(out) + "\n"
    out = ["# Logo and brand: 4 concepts", ""]
    if approved and approved.get("concept"):
        out += [f"**Chosen: concept {approved['concept']} ({approved['name']})**", ""]
    for i, c in enumerate(brand.get("concepts", []), 1):
        out += [f"## {i}. {c['name']}", "", c["idea"], "", f"*{c['tagline']}*", "", f"![logo {i}]({data_uri(c['logo_svg'])})", "",
                "| Role | Color |", "|---|---|", *(f"| {p['role']} | `{p['hex']}` {p['name']} |" for p in c["palette"]), "",
                f"Fonts: {c['typography']['heading']} / {c['typography']['body']}", "", c["rationale"], ""]
    return "\n".join(out)


def _approved_id(approved: dict[str, Any]) -> str:
    """Fingerprint of the approved files: brand_published only counts for the approval it was made from."""
    rows = [(f["path"], f.get("sha256") or hashlib.sha256(str(f.get("content", "")).encode("utf-8")).hexdigest())
            for f in approved.get("files", [])]
    return hashlib.sha256(json.dumps(rows).encode("utf-8")).hexdigest()[:16]


def _not_published(store, reason: str) -> list[str]:
    log.warning("brand of run %s not published: %s", store.run_id, reason)
    store.append_event({"event": "brand_not_published", "run_id": store.run_id, "reason": reason})
    return []


def _publish_plan(store, repo: Path, folder: str, approved: dict[str, Any]) -> tuple[list[tuple[Path, str, bytes]], str]:
    """(target, repo-relative path, bytes) per approved file, or a reason when one cannot be published."""
    copies = (store.path / RUN_COPY).resolve()
    plan = []
    for f in approved["files"]:
        target = (repo / folder / f["path"]).resolve()
        if not target.is_relative_to(repo) or any(p.lower() == ".git" for p in target.relative_to(repo).parts):
            return [], f"{folder}{f['path']} is outside the repository (layout brand_dir {folder!r})"
        if "content" in f:
            raw = f["content"].encode("utf-8")
        else:
            copy = (store.path / str(f.get("copy") or "")).resolve()
            if not f.get("copy") or not copy.is_relative_to(copies) or not copy.is_file():
                return [], f"the approved copy of {f['path']} is missing from the run folder; approve G-BRAND again"
            raw = copy.read_bytes()
            if hashlib.sha256(raw).hexdigest() != f.get("sha256"):
                return [], f"{f['path']} changed after G-BRAND approval (sha256 differs); approve G-BRAND again"
        plan.append((target, target.relative_to(repo).as_posix(), raw))
    return plan, ""


def publish_brand(store, ws, brand_dir: str) -> list[str]:
    """Commit the approved brand files into the repository's brand folder on the topic branch (once; again only if changed).

    Success records brand_published {files, commit} in the run state; a dirty checkout or any failure records nothing
    (an event says why), so build_context gives the UI agents no brand files that are not on the topic branch."""
    from ..workspace import GitError

    try:
        approved = store.read_artifact("brand_approved")
    except FileNotFoundError:
        return []
    if approved.get("mode") not in ("auto", "manual") or not approved.get("files"):
        return []
    if ws.topic not in ws.branches():
        return _not_published(store, f"the topic branch {ws.topic} does not exist yet")
    repo = Path(ws.repo).resolve()
    folder = brand_dir.replace("\\", "/").rstrip("/") + "/"
    plan, problem = _publish_plan(store, repo, folder, approved)
    if problem:
        return _not_published(store, problem)
    current = ws.git("branch", "--show-current", check=False)
    if current != ws.topic:
        if ws.git("status", "--porcelain", check=False):
            return _not_published(store, f"the checkout of {current or 'a detached HEAD'} has uncommitted changes")
        ws.git("checkout", "-q", ws.topic)
    written: list[str] = []
    created: set[str] = set()
    try:
        try:
            for target, rel, raw in plan:
                if target.exists() and target.read_bytes() == raw:
                    continue
                if not target.exists():
                    created.add(rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
                written.append(rel)
            if written:
                ws.git("add", "--", *written)
                ws.git("commit", "-q", "-m", f"{BRAND_COMMIT} {store.run_id} ({approved['mode']})")
            commit = ws.git("rev-parse", "HEAD")
        except (OSError, GitError) as exc:  # leave nothing behind for the branch checked out again below
            if written:
                ws.git("reset", "-q", "--", *written, check=False)
                for rel in created:
                    (repo / rel).unlink(missing_ok=True)
                if changed := [rel for rel in written if rel not in created]:
                    ws.git("checkout", "--", *changed, check=False)
            return _not_published(store, f"writing or committing the brand files failed: {exc}")
    finally:
        if current and current != ws.topic:
            ws.git("checkout", "-q", current, check=False)
    store.update_state(brand_published={"files": [rel for _, rel, _ in plan], "commit": commit, "approved": _approved_id(approved)})
    return written


def build_context(store, brand_dir: str) -> dict[str, Any] | None:
    """The approved brand for the UX and UI agents: palette, fonts, tagline and where the logo files are in the repository.
    None unless publish_brand put this approval's files on the topic branch (brand_published in the run state)."""
    try:
        approved = store.read_artifact("brand_approved")
    except FileNotFoundError:
        return None
    if approved.get("mode") not in ("auto", "manual"):
        return None
    published = store.load_state().get("brand_published") or {}
    if not published.get("commit") or published.get("approved") != _approved_id(approved):
        return None
    folder = brand_dir.replace("\\", "/").rstrip("/") + "/"
    ctx = {"folder": folder, "files": list(published.get("files") or [folder + f["path"] for f in approved.get("files", [])])}
    if approved["mode"] == "auto":
        ctx.update(name=approved["name"], tagline=approved["tagline"], palette=approved["palette"], typography=approved["typography"],
                   logo=folder + "logo.svg", favicon=folder + "favicon.svg", tokens_css=folder + "tokens.css")
    return ctx


def choose(store, concept: int, reviewer: str = "") -> dict[str, Any]:
    """The run page's Choose button: remember which of the auto concepts to take when G-BRAND is approved."""
    from datetime import UTC, datetime

    brand = store.read_artifact("brand")
    if brand.get("mode") != "auto" or not 1 <= int(concept) <= len(brand.get("concepts", [])):
        raise ValueError(f"this run has no brand concept {concept} to choose (Logo and brand: {brand.get('mode', 'none')})")
    picked = {"concept": int(concept), "concept_set": concept_set_id(brand["concepts"]), "by": reviewer or "run page",
              "at": datetime.now(UTC).isoformat()}
    store.update_state(brand_choice=picked)
    return picked


def set_location(store, location: str, reviewer: str = "") -> dict[str, Any]:
    """The run page's location box (manual mode): check the files there and remember the location for G-BRAND."""
    from datetime import UTC, datetime

    brand = store.read_artifact("brand")
    if brand.get("mode") != "manual":
        raise ValueError(f"this run does not use your own brand files (Logo and brand: {brand.get('mode', 'none')})")
    report = manual_report(location)
    if not report["problems"] and report["files"]:
        store.update_state(brand_choice={"location": location, "by": reviewer or "run page", "at": datetime.now(UTC).isoformat()})
    return report


def page_data(store) -> dict[str, Any]:
    """What the run page's S3c chooser shows: the concepts with previews or the manual files, and the current choice."""
    try:
        brand = store.read_artifact("brand")
    except FileNotFoundError:
        return {"brand_mode": "none", "ready": False}
    try:
        approved = store.read_artifact("brand_approved")
    except FileNotFoundError:
        approved = None
    out = {**gate_data(brand), "ready": True, "choice": current_choice(store, brand), "approved": approved is not None}
    if approved and approved.get("concept"):
        out["choice"] = {"concept": approved["concept"]}
    return out
