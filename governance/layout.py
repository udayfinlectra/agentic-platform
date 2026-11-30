"""Repository layout profiles (pure, no I/O beyond reading the platform's own profile files).

A profile (patterns/layouts/<name>.yaml, or a repository's own .agentic/layout.yaml; platform_core.layout resolves which one a
run uses) says where each kind of component lives in the target repository and derives every other place from the
component's module_path: its tests, UX specs, migrations, contract tests, import root and Python package, plus the application
entry, the app shell files, pytest's search paths, the packaging files, the documents and release folders.

Patterns use {module} (a folder name), {package} (a Python identifier), {path} (zero or more folders, "a/b/"), {slug} (the slug
of the component's name) and {code} (the component's module_path). The first variant of a kind whose `code` pattern matches the
module_path is used. Every stage reads paths from here instead of hard-coding backend/app/, frontend/ or tests/.
"""

from __future__ import annotations

import copy
import fnmatch
import re
from functools import cache
from pathlib import Path
from typing import Any

import yaml

PROFILES = Path(__file__).resolve().parents[1] / "patterns" / "layouts"
DEFAULT = "python-web-v1"
_TOKEN = re.compile(r"\{(module|package|path|slug|code)\}")
_PIECE = {"module": r"[a-z0-9][a-z0-9_-]*", "package": r"[A-Za-z_][A-Za-z0-9_]*", "path": r"(?:[^/]+/)*", "slug": r"[a-z0-9-]+"}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


@cache
def _profile_file(name: str) -> dict[str, Any]:
    path = PROFILES / f"{name}.yaml"
    if not isinstance(name, str) or name not in profile_names() or not path.is_file():  # no path tricks in `extends:`
        raise ValueError(f"unknown repository layout {name!r} (patterns/layouts/: {', '.join(profile_names())})")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def profile_names() -> list[str]:
    return sorted(p.stem for p in PROFILES.glob("*.yaml"))


def load_profile(name: str = DEFAULT) -> dict[str, Any]:
    return copy.deepcopy(_profile_file(name))


def merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """A repository's layout file: `extends: <profile>` plus overrides (dicts merge, everything else replaces)."""
    out = copy.deepcopy(base)
    for key, value in over.items():
        if key == "extends":
            continue
        out[key] = merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else copy.deepcopy(value)
    return out


def of(arch: dict[str, Any] | None) -> dict[str, Any]:
    """The layout an architecture was designed with (architectures from before layouts: the default)."""
    layout = (arch or {}).get("layout")
    return layout if isinstance(layout, dict) and layout.get("components") else load_profile(DEFAULT)


def norm_dir(path: str) -> str:
    p = str(path or "").replace("\\", "/").strip()
    p = re.sub(r"^\./", "", p)
    return p if not p or p.endswith("/") else p + "/"


def _regex(pattern: str) -> re.Pattern[str]:
    out, pos, seen = "", 0, set()
    for m in _TOKEN.finditer(pattern):
        out += re.escape(pattern[pos:m.start()])
        name = m.group(1)
        if name == "code":
            raise ValueError("a code pattern cannot contain {code}")
        out += f"(?P={name})" if name in seen else f"(?P<{name}>{_PIECE[name]})"
        seen.add(name)
        pos = m.end()
    return re.compile(out + re.escape(pattern[pos:]) + r"\Z")


def expand(pattern: str | None, values: dict[str, str]) -> str | None:
    if pattern is None:
        return None
    return _TOKEN.sub(lambda m: values.get(m.group(1), m.group(0)), pattern)


def example(pattern: str) -> str:
    """A concrete example of a code pattern, for prompts and error messages."""
    return expand(pattern, {"module": "orders", "package": "orders", "path": "orders/", "slug": "orders"}) or ""


def match(layout: dict[str, Any], kind: str, module_path: str) -> tuple[dict[str, Any], dict[str, str]] | None:
    """(variant, values) of the first variant of `kind` whose code pattern matches module_path, else None."""
    mp = norm_dir(module_path)
    for variant in layout.get("components", {}).get(kind, []) or []:
        m = _regex(variant["code"]).match(mp)
        if not m:
            continue
        values = {k: v for k, v in m.groupdict().items() if v is not None}
        if "package" not in values and "module" in values:
            values["package"] = values["module"].replace("-", "_")
        if variant.get("package_is_module") and values.get("package") != values.get("module"):
            continue
        return variant, values
    return None


def kinds(layout: dict[str, Any]) -> list[str]:
    return [k for k, v in (layout.get("components") or {}).items() if v]


def component_paths(layout: dict[str, Any], comp: dict[str, Any]) -> dict[str, Any]:
    """Every place derived from one component: code, import_root, package (dotted import name), tests, ux, migrations,
    contract_tests, docs (folders ending in "/", or None when the layout has none) and files (name hints)."""
    mp = norm_dir(comp["module_path"])
    found = match(layout, comp["kind"], mp)
    variants = (layout.get("components") or {}).get(comp["kind"]) or [{}]
    variant, values = found if found else (variants[0], {"module": mp.rstrip("/").rsplit("/", 1)[-1], "path": ""})
    values = {**values, "slug": slug(comp.get("name", "")), "code": mp}
    values.setdefault("package", values.get("module", "").replace("-", "_"))
    import_root = expand(variant.get("import_root"), values)
    if import_root is None:
        package = None
    else:
        import_root = norm_dir(import_root) if import_root else ""
        inner = mp.removeprefix(import_root)
        package = inner.strip("/").replace("/", ".") or None
    paths = {key: (norm_dir(expand(variant[key], values)) if variant.get(key) else None)
             for key in ("tests", "ux", "migrations", "contract_tests", "docs")}
    return {"code": mp, "import_root": import_root, "package": package, **paths, "files": dict(variant.get("files") or {}),
            "matched": found is not None, "values": values}


def inside(path: str, folder: str | None) -> bool:
    """`path` (a file or folder) is inside `folder`."""
    if not folder:
        return False
    return path.replace("\\", "/").startswith(norm_dir(folder))


def entry_point(arch: dict[str, Any]) -> dict[str, Any]:
    """Where the whole backend application starts, for the architecture's layout: {module, object, component_id, file, target
    ("module:object"), import_root, shell (files the owner writes besides its own folder), routers [{file, module}],
    middleware [{path, module}], frontend [paths to serve]}. Tests import it, the container runs it, its owner writes it."""
    layout = of(arch)
    spec = layout.get("app_entry") or {}
    chosen = arch.get("app_entry") or {}
    comps = {c["id"]: c for c in arch.get("components", [])}
    if spec.get("file"):  # fixed by the layout: the architect only names the owner
        module, obj, file = spec["module"], spec.get("object", "app"), spec["file"]
        import_root = norm_dir(spec.get("import_root", ""))
        shell = list(spec.get("shell") or [])
    else:
        default = spec.get("default") or {"module": "backend.app.main", "object": "app"}
        module, obj = chosen.get("module") or default["module"], chosen.get("object") or default.get("object", "app")
        owner = comps.get(chosen.get("component_id", ""))
        import_root = (component_paths(layout, owner)["import_root"] or "") if owner else ""
        file = import_root + module.replace(".", "/") + ".py"
        shell = []
    routers, middleware, frontend = [], [], []
    for c in arch.get("components", []):
        p = component_paths(layout, c)
        if c.get("kind") in ("backend", "integration"):
            rel = (p["files"].get("router") or "router.py")
            routers.append({"file": p["code"] + rel, "module": ".".join(x for x in (p["package"], rel.removesuffix(".py").replace("/", ".")) if x)})
        elif c.get("kind") == "middleware":
            middleware.append({"path": p["code"], "module": p["package"]})
        elif c.get("kind") == "frontend":
            frontend.append(p["code"])
    return {"module": module, "object": obj, "component_id": chosen.get("component_id", ""), "file": file, "target": f"{module}:{obj}",
            "import_root": import_root, "shell": shell, "routers": routers, "middleware": middleware, "frontend": frontend,
            "fixed_by_layout": bool(spec.get("file"))}


def is_test_path(layout: dict[str, Any], path: str, arch: dict[str, Any] | None = None) -> bool:
    """A test file or folder of this layout: under a component's tests folder or contract tests, under the layout's test
    paths, or a test_*.py / conftest.py anywhere under a folder named tests."""
    p = path.replace("\\", "/")
    roots = [norm_dir(t) for t in (layout.get("python") or {}).get("testpaths", [])]
    for c in (arch or {}).get("components", []):
        cp = component_paths(layout, c)
        roots += [x for x in (cp["tests"], cp["contract_tests"]) if x]
    if any(p.startswith(r) for r in roots):
        return True
    return "tests" in p.split("/")[:-1]


def pytest_setup(layout: dict[str, Any], arch: dict[str, Any] | None, exists=lambda p: True) -> dict[str, list[str]]:
    """What pytest needs for this repository (paths relative to its root): test folders to collect, the pythonpath (every
    component's import root plus the layout's), and the folders to measure coverage on. `exists(path)` filters out folders
    that are not in the repository (yet)."""
    py = layout.get("python") or {}
    tests, pythonpath, cov = [], list(py.get("pythonpath") or []), list(py.get("coverage") or [])
    for c in (arch or {}).get("components", []):
        cp = component_paths(layout, c)
        if cp["tests"]:
            tests.append(cp["tests"].rstrip("/"))
        if cp["import_root"]:
            pythonpath.append(cp["import_root"].rstrip("/"))
        if c.get("kind") in ("backend", "integration", "middleware") and py.get("coverage") == []:  # [] = every code folder
            cov.append(cp["code"].rstrip("/"))
    entry = entry_point(arch or {}) if arch else None
    if entry and entry["import_root"]:
        pythonpath.append(entry["import_root"].rstrip("/"))
    tests += [t.rstrip("/") for t in py.get("testpaths") or []]

    def unique(items):
        out = []
        for x in items:
            x = x.replace("\\", "/") or "."
            if x not in out and (x == "." or exists(x)):
                out.append(x)
        return out

    test_dirs = [t for t in unique(tests) if not any(t != o and t.startswith(o + "/") for o in unique(tests))]
    return {"tests": test_dirs, "pythonpath": unique(pythonpath), "coverage": unique(cov)}


def packaging(layout: dict[str, Any]) -> dict[str, str]:
    """The packaging files: dockerfile, compose, requirements, env_example, release_notes, health ("" = none)."""
    return {k: v for k, v in (layout.get("packaging") or {}).items() if isinstance(v, str)}


def package_scope(layout: dict[str, Any]) -> list[str]:
    return [v for v in packaging(layout).values() if v]


def non_product(layout: dict[str, Any], path: str) -> bool:
    """A file that does not count as product code (README placeholders, docs, CI, dotfiles, ...) for intake check N01."""
    p = path.replace("\\", "/")
    return any(fnmatch.fnmatchcase(p, g) or (g.startswith("**/") and fnmatch.fnmatchcase(p, g[3:]))
               for g in layout.get("non_product") or [])


def detect(layout: dict[str, Any], files: list[str]) -> bool:
    """The layout's `detect` globs (folders like "modules/*/src/") are present in the repository's file list."""
    globs = layout.get("detect") or []
    if not globs:
        return False
    dirs = {"/".join(f.replace("\\", "/").split("/")[:i]) + "/" for f in files for i in range(1, f.count("/") + 1)}
    return all(any(fnmatch.fnmatchcase(d, g) for d in dirs) for g in globs)


def prompt_block(layout: dict[str, Any]) -> str:
    """The layout, for the architect and the planner: allowed component folders per kind with an example, the app entry,
    reserved folders and where tests, UX, migrations and contracts go."""
    lines = [f"Repository layout: {layout['name']} — {layout.get('description', '').strip()}", "",
             ("module_path of each component must match its kind (placeholders: {module} a folder name, {package} a Python "
             "package, {path} any sub-folders):")]
    for kind, variants in (layout.get("components") or {}).items():
        for v in variants or []:
            extra = ", ".join(f"{k}: {v[k]}" for k in ("tests", "ux", "migrations", "contract_tests") if v.get(k))
            same = " ({package} must equal {module})" if v.get("package_is_module") else ""
            lines.append(f"- {kind}: {v['code']}{same} (e.g. {example(v['code'])}); {extra}")
    spec = layout.get("app_entry") or {}
    if spec.get("file"):
        lines.append(f"- app_entry is fixed by the layout: module {spec['module']}, object {spec.get('object', 'app')}, file "
                     f"{spec['file']}; name the backend component that owns it (component_id). Its build task also writes "
                     f"{', '.join(spec.get('shell') or [])}.")
    if layout.get("isolate_modules"):
        lines.append("- modules are isolated: the code of a backend or integration component never imports another backend or "
                     "integration component's package (no `import <other>` or `from <other> import ...`); use its endpoints or "
                     "events instead (check K12). Only the app_entry shell wires the modules together.")
    lines.append(f"- reserved (no component here): {', '.join(layout.get('reserved') or []) or 'none'}")
    return "\n".join(lines)


ISOLATED_KINDS = ("backend", "integration")


def isolated_packages(layout: dict[str, Any], arch: dict[str, Any] | None, comp: dict[str, Any]) -> list[str]:
    """The Python packages `comp` may not import when the layout isolates its modules (`isolate_modules: true`): the
    packages of every other backend and integration component. Empty when the layout does not isolate modules or `comp`
    is not a backend or integration component."""
    if not layout.get("isolate_modules") or comp.get("kind") not in ISOLATED_KINDS:
        return []
    own = component_paths(layout, comp)["package"]
    out: list[str] = []
    for c in (arch or {}).get("components", []):
        if c.get("id") == comp.get("id") or c.get("kind") not in ISOLATED_KINDS:
            continue
        pkg = component_paths(layout, c)["package"]
        if pkg and pkg != own and pkg not in out:
            out.append(pkg)
    return out


_DRIVE = re.compile(r"^[A-Za-z]:")


def unsafe_path(path: Any) -> str | None:
    """Why a path from a layout is not a safe repository-relative path (absolute, a drive letter, a home folder or a '..'
    segment), else None."""
    if not isinstance(path, str):
        return None
    p = path.strip().replace("\\", "/")
    if p.startswith("/"):
        return "is absolute"
    if _DRIVE.match(p):
        return "has a drive letter"
    if p.startswith("~"):
        return "points into a home folder"
    if ".." in p.split("/"):
        return "contains '..'"
    return None


def unsafe_paths(layout: dict[str, Any]) -> list[str]:
    """Every path-like field of a layout that would reach outside the repository: component folders and file names,
    packaging files, docs folders, the release infrastructure folder, the brand folder, the app entry and python paths."""
    fields: list[tuple[str, Any]] = []
    for kind, variants in (layout.get("components") or {}).items():
        for i, v in enumerate(variants or []):
            if not isinstance(v, dict):
                continue
            for key in ("code", "tests", "ux", "migrations", "contract_tests", "docs", "import_root"):
                fields.append((f"components.{kind}[{i}].{key}", v.get(key)))
            for name, value in (v.get("files") or {}).items():
                fields.append((f"components.{kind}[{i}].files.{name}", value))
    for key, value in (layout.get("packaging") or {}).items():
        fields.append((f"packaging.{key}", value))
    docs = layout.get("docs") or {}
    fields += [(f"docs.{k}", docs.get(k)) for k in ("root", "fallback")]
    fields.append(("release.infra_dir", (layout.get("release") or {}).get("infra_dir")))
    fields.append(("brand_dir", layout.get("brand_dir")))
    entry = layout.get("app_entry") or {}
    fields += [(f"app_entry.{k}", entry.get(k)) for k in ("file", "import_root")]
    fields += [(f"app_entry.shell[{i}]", s) for i, s in enumerate(entry.get("shell") or [])]
    for key in ("pythonpath", "testpaths", "coverage"):
        fields += [(f"python.{key}[{i}]", s) for i, s in enumerate((layout.get("python") or {}).get(key) or [])]
    problems = []
    for name, value in fields:
        why = unsafe_path(value)
        if why:
            problems.append(f"{name} {value!r} {why}: layout paths must stay inside the repository")
    return problems
