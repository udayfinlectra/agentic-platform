"""Deterministic checks for build-stage output (blueprint §7 V2–V5). No LLM.

K01 contract       bundle matches contracts/code_bundle.schema.json
K02 file scope     every path is relative, safe and inside the task's file scope
K03 duplicates     no path written twice
K04 syntax         every .py file compiles
K05 secrets        no hard-coded keys, tokens or passwords
K06 size           no file larger than 200 kB, no empty file
K07 routes         backend: every endpoint assigned to the component appears in its code (V2)
K08 UI calls       frontend: every /api/... path in the code matches an endpoint in the API contract (V2)
K09 AC coverage    tests: every acceptance criterion of the component's FRs has a test naming it
U01 UX coverage    UX: every FR of the component is on a screen; every action calls an existing endpoint
K10 app entry      the component that owns the architecture's app_entry writes that file and defines the object in it
K11 test folders   tests: when the repository layout names test folders (e.g. unit, boundary), every test file in the
                   component's tests folder is inside one of them
K12 module imports when the repository layout isolates its modules (isolate_modules), the code of a backend or integration
                   component (S7, S7c) imports no other backend or integration component's package
"""

from __future__ import annotations

import ast
import fnmatch
import re
from typing import Any

from .contracts import check_contract
from .urs_checks import CheckResult

SECRET_PATTERNS = [
    re.compile(r"sk-(ant|live|proj|test)[-_][A-Za-z0-9]{12,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"(?i)(password|passwd|secret|api_key|apikey|token)\s*[:=]\s*['\"][^'\"\s{}$]{8,}['\"]"),
]
MAX_BYTES = 200_000


def _result(cid: str, name: str, problems: list[str]) -> CheckResult:
    return CheckResult(cid, name, not problems, tuple(problems))


def _in_scope(path: str, scope: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, g) or path.startswith(g.removesuffix("**")) for g in scope)


def check_bundle(bundle: dict[str, Any], scope: list[str]) -> list[CheckResult]:
    contract = check_contract("code_bundle", bundle)
    results = [_result("K01", "contract", list(contract.errors))]
    if not contract.ok:
        return results
    files = bundle["files"]
    problems = []
    for f in files:
        p = f["path"]
        if p.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", p) or ".." in p.split("/") or "\\" in p:
            problems.append(f"{p!r} is not a safe relative path with forward slashes")
        elif not _in_scope(p, scope):
            problems.append(f"{p} is outside the file scope {scope}")
    results.append(_result("K02", "file scope", problems))
    paths = [f["path"] for f in files]
    results.append(_result("K03", "duplicates", [f"{p} written more than once" for p in sorted({p for p in paths if paths.count(p) > 1})]))
    problems = []
    for f in files:
        if f["path"].endswith(".py"):
            try:
                compile(f["content"], f["path"], "exec")
            except SyntaxError as exc:
                problems.append(f"{f['path']}:{exc.lineno}: {exc.msg}")
    results.append(_result("K04", "syntax", problems))
    results.append(_result("K05", "secrets", [f"{f['path']} contains what looks like a secret" for f in files
                                              if any(p.search(f["content"]) for p in SECRET_PATTERNS)]))
    results.append(_result("K06", "size", [f"{f['path']} is empty" for f in files if not f["content"].strip()]
                           + [f"{f['path']} is larger than {MAX_BYTES} bytes" for f in files if len(f["content"].encode()) > MAX_BYTES]))
    return results


# Backend source in any language the stack options offer (route check), and UI files of every offered frontend (UI call check)
SOURCE_SUFFIXES = (".py", ".ts", ".js", ".java", ".kt", ".cs", ".go")
UI_SUFFIXES = (".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".html")


def check_routes(bundle: dict[str, Any], endpoints: list[dict[str, Any]]) -> CheckResult:
    code = "\n".join(f["content"] for f in bundle["files"] if f["path"].endswith(SOURCE_SUFFIXES))
    missing = []
    for ep in endpoints:
        tail = ep["path"]
        variants = {tail, tail.removeprefix("/api")}
        if not any(v and v in code for v in variants) or ep["method"].lower() not in code.lower():
            missing.append(f"{ep['id']} {ep['method']} {ep['path']} is not implemented")
    return _result("K07", "routes", missing)


def _pattern(path: str) -> re.Pattern[str]:
    return re.compile("^" + re.sub(r"\\\{[^/]+?\\\}", r"[^/]+", re.escape(path)) + "$")


def check_ui_calls(bundle: dict[str, Any], endpoints: list[dict[str, Any]]) -> CheckResult:
    patterns = [_pattern(ep["path"]) for ep in endpoints]
    problems = []
    for f in bundle["files"]:
        if not f["path"].endswith(UI_SUFFIXES):
            continue
        for raw in re.findall(r"['\"`](/api/[^'\"`?#\s]*)", f["content"]):
            path = re.sub(r"\$\{[^}]+\}", "x", raw).rstrip("/") or raw
            if not any(p.match(path) or p.match(path + "/") for p in patterns):
                problems.append(f"{f['path']} calls {raw}, which is not in the API contract")
    return _result("K08", "UI calls", problems)


def check_ac_coverage(bundle: dict[str, Any], ac_ids: list[str]) -> CheckResult:
    names = " ".join(re.findall(r"def (test_\w+)", "\n".join(f["content"] for f in bundle["files"]))).lower()
    return _result("K09", "AC coverage", [f"{ac} has no test named test_{ac.lower().replace('-', '_')}_..." for ac in ac_ids
                                          if f"test_{ac.lower().replace('-', '_')}" not in names])


def check_app_entry(bundle: dict[str, Any], entry: dict[str, Any]) -> CheckResult:
    """The owner of app_entry writes entry['file'] and defines entry['object'] there (assignment, def or class)."""
    files = {f["path"]: f["content"] for f in bundle["files"]}
    if entry["file"] not in files:
        missing = (f"write the application entry {entry['file']} defining `{entry['object']}` "
                   f"(the architecture's app_entry, imported as {entry['target']})")
        return _result("K10", "app entry", [missing])
    defined = re.compile(rf"^(\s*{re.escape(entry['object'])}\s*(:[^=]+)?=|(async\s+)?def\s+{re.escape(entry['object'])}\b|"
                         rf"class\s+{re.escape(entry['object'])}\b)", re.MULTILINE)
    ok = defined.search(files[entry["file"]])
    return _result("K10", "app entry", [] if ok else [f"{entry['file']} does not define `{entry['object']}`"])


def _is_test_file(name: str) -> bool:
    return name.startswith("test_") or name.endswith("_test.py") or re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", name) is not None


def check_test_folders(bundle: dict[str, Any], tests_dir: str, folders: list[str]) -> CheckResult:
    """Test files in the component's tests folder sit in one of the layout's test folders (tests_dir/<folder>/...); shared
    files (conftest.py, __init__.py, fixtures) may be anywhere in the tests folder."""
    base = tests_dir.replace("\\", "/").rstrip("/") + "/"
    roots = tuple(f"{base}{f.strip('/')}/" for f in folders)
    problems = [f"{f['path']} is a test outside the test folders {', '.join(roots)} of the repository layout" for f in bundle["files"]
                if f["path"].startswith(base) and _is_test_file(f["path"].rsplit("/", 1)[-1]) and not f["path"].startswith(roots)]
    return _result("K11", "test folders", problems)


def _imported(source: str) -> list[tuple[int, str]]:
    """(line, dotted name) of every absolute import in Python source (none when it does not parse; K04 reports that)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            out.append((node.lineno, node.module))
    return out


def check_imports(bundle: dict[str, Any], code_dir: str, forbidden: list[str]) -> CheckResult:
    """Python files in the component's code folder do not import any of the `forbidden` packages (the other modules'
    packages when the layout isolates modules). Files outside the code folder (the app shell that wires the modules) may."""
    base = code_dir.replace("\\", "/").rstrip("/") + "/"
    problems = []
    for f in bundle["files"]:
        if not f["path"].endswith(".py") or not f["path"].replace("\\", "/").startswith(base):
            continue
        for line, name in _imported(f["content"]):
            hit = next((pkg for pkg in forbidden if name == pkg or name.startswith(pkg + ".")), None)
            if hit:
                problems.append(f"{f['path']}:{line} imports {name}, another module's package ({hit}); modules are isolated in "
                                "this repository layout: use that module's endpoints or events instead")
    return _result("K12", "module imports", problems)


def check_ux(spec: dict[str, Any], fr_ids: list[str], endpoint_ids: set[str]) -> CheckResult:
    on_screen = {f for s in spec["screens"] for f in s["fr_refs"]}
    problems = [f"{f} is on no screen" for f in fr_ids if f not in on_screen]
    problems += [f"{s['id']} action {a['label']!r} calls unknown endpoint {a['endpoint_id']}" for s in spec["screens"]
                 for a in s["actions"] if a["endpoint_id"] not in endpoint_ids]
    problems += [] if spec["screens"] else ["no screens"]
    return _result("U01", "UX coverage", problems)
