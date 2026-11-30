"""Deterministic checks for the logo and brand stage (S3c). No LLM.

B01 contract     the output matches contracts/brand_concepts.schema.json (exactly 4 concepts)
B02 svg safe     every SVG is well-formed XML with an <svg> root and a viewBox, and has no script, foreignObject, event handler,
                 external reference (href other than "#id" or an embedded image), style import, entity declaration or
                 processing instruction other than the leading <?xml ...?> declaration; <set>/<animate*> may not target
                 href, and their values/to/from/by pass the same href allow-list when they hold a URL
B03 svg size     every SVG is at most 60 kB; favicon and mark have a square viewBox
B04 palette      roles primary, background and text are present; text on background has a contrast of at least 4.5:1 (WCAG AA)
B05 distinct     the four concepts have different names and different logos
M01 files        a manual brand folder or file exists, holds only images, fonts and documents of allowed types, each at most 5 MB
                 and 25 MB together, and every SVG passes B02. Hidden files and folders and links are skipped; the walk
                 stops with one "location too large" problem after 200 files, 25 MB or 20 problems
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .contracts import check_contract
from .urs_checks import CheckResult

MAX_SVG = 60_000
MAX_FILE, MAX_TOTAL = 5_000_000, 25_000_000
IMAGE_TYPES = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico"}
FONT_TYPES = {".ttf", ".otf", ".woff", ".woff2"}
DOCUMENT_TYPES = {".pdf", ".md", ".txt"}  # taken, but listed separately so the person sees them at G-BRAND
ALLOWED_TYPES = IMAGE_TYPES | FONT_TYPES | DOCUMENT_TYPES
MAX_FILES, MAX_PROBLEMS, MAX_ENTRIES = 200, 20, 5_000  # a manual location larger than this is refused, not walked
_BAD_TAGS = {"script", "foreignobject", "iframe", "object", "embed", "audio", "video", "handler", "listener"}
_ANIMATION_TAGS = {"set", "animate", "animatemotion", "animatetransform", "animatecolor"}
_HREF = re.compile(r"^(#[\w.-]+|data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=\s]+)$")
_URLISH = re.compile(r"^([a-z][a-z0-9+.-]*:|//)")
_XML_DECL = re.compile(r"^<\?xml\s[^?]*\?>", re.IGNORECASE)


def kind_of(path: str | Path) -> str:
    ext = Path(path).suffix.lower()
    return "image" if ext in IMAGE_TYPES else "font" if ext in FONT_TYPES else "document"


def _squash(value: str) -> str:
    """The value as a browser reads a URL: ASCII whitespace and control characters removed, lower case."""
    return re.sub(r"[\x00-\x20\x7f]+", "", value).lower()


def _result(cid: str, name: str, problems: list[str]) -> CheckResult:
    return CheckResult(cid, name, not problems, tuple(problems))


def svg_problems(text: str, label: str, square: bool = False) -> list[str]:
    """Why an SVG is not safe to show in a page or commit as a logo ([] when it is)."""
    problems = []
    if len(text.encode("utf-8")) > MAX_SVG:
        problems.append(f"{label}: {len(text.encode('utf-8')) // 1000} kB, at most {MAX_SVG // 1000} kB")
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.IGNORECASE):
        problems.append(f"{label}: no DOCTYPE or ENTITY declarations")
        return problems
    body = text.lstrip("﻿ \t\r\n")
    if "<?" in _XML_DECL.sub("", body, count=1):  # ElementTree drops PIs, so e.g. <?xml-stylesheet href=...?> would pass
        problems.append(f"{label}: no processing instructions (such as <?xml-stylesheet?>) other than the <?xml ...?> declaration")
        return problems
    try:
        root = ET.fromstring(body.strip())
    except ET.ParseError as exc:
        return [*problems, f"{label}: not well-formed XML ({exc})"]
    if root.tag.rsplit("}", 1)[-1].lower() != "svg":
        return [*problems, f"{label}: the root element must be <svg>"]
    box = root.get("viewBox") or ""
    nums = [float(x) for x in re.split(r"[\s,]+", box.strip()) if re.fullmatch(r"-?\d+(\.\d+)?", x)] if box else []
    if len(nums) != 4 or nums[2] <= 0 or nums[3] <= 0:
        problems.append(f"{label}: needs a viewBox with a positive width and height")
    elif square and abs(nums[2] - nums[3]) > 1e-6:
        problems.append(f"{label}: the viewBox must be square (got {nums[2]:g} x {nums[3]:g})")
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1].lower()
        if tag in _BAD_TAGS:
            problems.append(f"{label}: <{tag}> is not allowed")
        for attr, value in el.attrib.items():
            name = attr.rsplit("}", 1)[-1].lower()
            squashed = _squash(value)
            if name.startswith("on"):
                problems.append(f"{label}: event handler {name} is not allowed")
            elif name == "href" and not _HREF.match(value.strip()):
                problems.append(f"{label}: href {value[:60]!r} must point inside the SVG (#id) or be an embedded image")
            elif tag in _ANIMATION_TAGS and name == "attributename" and squashed.rsplit(":", 1)[-1] == "href":
                problems.append(f"{label}: <{tag}> may not change href")
            elif tag in _ANIMATION_TAGS and name in ("values", "to", "from", "by") and any(
                    _URLISH.match(_squash(v)) and not _HREF.match(v.strip()) for v in value.split(";")):
                problems.append(f"{label}: <{tag}> {name} {value[:60]!r} must point inside the SVG (#id) or be an embedded image")
            elif ("javascript:" in squashed or "vbscript:" in squashed
                  or re.search(r"url\(['\"]?(https?:|//)", squashed)):
                problems.append(f"{label}: external or script reference in {name}")
        if tag == "style" and re.search(r"@import|url\(\s*['\"]?(https?:|//)", el.text or "", re.IGNORECASE):
            problems.append(f"{label}: <style> may not import or load external resources")
    return sorted(set(problems), key=problems.index)


def _luminance(hex_color: str) -> float:
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def palette_problems(palette: list[dict[str, Any]], label: str) -> list[str]:
    roles = {p["role"]: p["hex"] for p in palette}
    problems = [f"{label}: the palette needs a {r} color" for r in ("primary", "background", "text") if r not in roles]
    if "text" in roles and "background" in roles and contrast(roles["text"], roles["background"]) < 4.5:
        problems.append(f"{label}: text {roles['text']} on background {roles['background']} has a contrast of "
                        f"{contrast(roles['text'], roles['background']):.1f}:1; it must be at least 4.5:1")
    return problems


def check_concepts(output: dict[str, Any]) -> list[CheckResult]:
    contract = check_contract("brand_concepts", output)
    results = [_result("B01", "contract", list(contract.errors))]
    if not contract.ok:
        return results
    safe, size, palette = [], [], []
    for i, c in enumerate(output["concepts"], 1):
        for key, square in (("logo_svg", False), ("mark_svg", True), ("favicon_svg", True)):
            for p in svg_problems(c[key], f"concept {i} {key}", square):
                (size if ("kB" in p or "square" in p) else safe).append(p)
        palette += palette_problems(c["palette"], f"concept {i}")
    results += [_result("B02", "svg safe", safe), _result("B03", "svg size", size), _result("B04", "palette", palette)]
    names = [c["name"].strip().lower() for c in output["concepts"]]
    logos = [re.sub(r"\s+", "", c["logo_svg"]) for c in output["concepts"]]
    results.append(_result("B05", "distinct", (["two concepts have the same name"] if len(set(names)) < 4 else [])
                           + (["two concepts have the same logo"] if len(set(logos)) < 4 else [])))
    return results


class _TooLarge(Exception):
    pass


def _is_link(entry: os.DirEntry) -> bool:
    return entry.is_symlink() or bool(getattr(entry, "is_junction", lambda: False)())


def _walk(root: Path):
    """The files under root, lazily and depth first; hidden files and folders, symlinks and junctions are skipped."""
    seen, stack = 0, [root]
    while stack:
        entries = []
        try:
            with os.scandir(stack.pop()) as it:
                for entry in it:
                    seen += 1
                    if seen > MAX_ENTRIES:
                        raise _TooLarge
                    entries.append(entry)
        except OSError:
            continue
        folders = []
        for entry in sorted(entries, key=lambda e: e.name):
            if entry.name.startswith(".") or _is_link(entry):
                continue
            if entry.is_dir(follow_symlinks=False):
                folders.append(Path(entry.path))
            elif entry.is_file(follow_symlinks=False):
                yield Path(entry.path)
        stack += reversed(folders)


def manual_files(location: str | Path) -> tuple[list[Path], list[str]]:
    """(files to take, problems) for a manual brand location: one file or a folder (searched recursively, with limits)."""
    root = Path(str(location).strip().strip('"'))
    if not str(location).strip():
        return [], ["no location given: enter the folder or file with your logo and brand files"]
    if not root.exists():
        return [], [f"{root} does not exist"]
    if root.is_file() and root.is_symlink():
        return [], [f"{root} is a link: enter the file itself"]
    problems, total, keep = [], 0, []
    try:
        for count, f in enumerate([root] if root.is_file() else _walk(root), 1):
            if count > MAX_FILES:
                raise _TooLarge
            ext = f.suffix.lower()
            if ext not in ALLOWED_TYPES:
                problems.append(f"{f.name}: {ext or 'no extension'} is not a logo, font or document type ({', '.join(sorted(ALLOWED_TYPES))})")
            else:
                size = f.stat().st_size
                total += size
                if total > MAX_TOTAL:
                    raise _TooLarge
                if size > MAX_FILE:
                    problems.append(f"{f.name}: {size // 1_000_000} MB, at most {MAX_FILE // 1_000_000} MB per file")
                else:
                    if ext == ".svg":
                        problems += svg_problems(f.read_text(encoding="utf-8", errors="replace"), f.name)
                    keep.append(f)
            if len(problems) > MAX_PROBLEMS:
                raise _TooLarge
    except _TooLarge:
        too_large = (f"{root}: location too large (more than {MAX_FILES} files, {MAX_TOTAL // 1_000_000} MB or "
                     f"{MAX_PROBLEMS} problems); enter the folder that holds only your brand files")
        return [], [*problems[:MAX_PROBLEMS], too_large]
    keep.sort()
    if not any(f.suffix.lower() in IMAGE_TYPES for f in keep):
        problems.append("no logo image found (svg, png, jpg, webp, gif or ico)")
    return keep, problems


def check_manual(location: str | Path) -> list[CheckResult]:
    _, problems = manual_files(location)
    return [_result("M01", "files", problems)]
