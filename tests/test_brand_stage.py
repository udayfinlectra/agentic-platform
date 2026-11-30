"""S3c Logo and brand: 4 auto concepts with safe SVGs to choose from at G-BRAND, or the person's own files; the choice is
committed into the repository's brand folder."""

import json

import pytest

from governance.brand_checks import check_concepts, contrast, manual_files, svg_problems
from governance.urs_checks import failures
from platform_core.gates import GateDecision
from platform_core.runstore import RunStore
from platform_core.scheduler import TaskContext, TaskSpec
from platform_core.stages import brand as B
from platform_core.stages.callers import GatewayCaller
from tests import test_requirements_stage as R


def concept(i, **over):
    c = {"name": f"Concept {i}", "idea": f"Tiles forming a shape {i}", "tagline": "Many models. One picture.",
         "palette": [{"role": "primary", "hex": "#2F5BD3", "name": "Blue"}, {"role": "background", "hex": "#FFFFFF", "name": "White"},
                     {"role": "text", "hex": "#1D1D1B", "name": "Ink"}],
         "typography": {"heading": '"Inter", system-ui, sans-serif', "body": "system-ui, sans-serif"},
         "logo_svg": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 96"><rect width="{80 + i}" height="80" fill="#2F5BD3"/>'
                     '<text x="100" y="60" font-family="system-ui">Mosaic</text></svg>',
         "mark_svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"><circle cx="48" cy="48" r="40" fill="#2F5BD3"/></svg>',
         "favicon_svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" fill="#2F5BD3"/></svg>',
         "rationale": "Simple and readable."}
    return {**c, **over}


def store_with_urs(tmp_path):
    store = RunStore.create(tmp_path / "runs", "run-b", need="An AI aggregator", work_type="new_development", topic_branch="feature/x")
    store.write_artifact("urs_approved", {"title": "AIMosaic", "summary": "Many models in one place", "actors": [{"name": "Member"}]})
    return store


def test_unsafe_or_broken_svgs_are_refused():
    assert svg_problems(concept(1)["logo_svg"], "logo") == []
    bad = {
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><script>alert(1)</script></svg>': "<script>",
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9" onload="x()"/>': "event handler",
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:x="http://www.w3.org/1999/xlink" viewBox="0 0 9 9"><image x:href="https://evil/x.png"/></svg>': "href",
        '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>': "viewBox",
        '<svg viewBox="0 0 9 9"><rect></svg>': "well-formed",
        '<!DOCTYPE svg [<!ENTITY x "y">]><svg viewBox="0 0 9 9"/>': "ENTITY",
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><style>@import url(https://x/y.css);</style></svg>': "import",
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><a href="javascript:alert(1)"><rect/></a></svg>': "href",
    }
    for svg, word in bad.items():
        assert any(word in p for p in svg_problems(svg, "x")), (svg, svg_problems(svg, "x"))
    assert any("square" in p for p in svg_problems(concept(1)["logo_svg"], "mark", square=True))


def test_four_distinct_concepts_with_readable_colors_pass():
    good = {"concepts": [concept(i) for i in range(1, 5)]}
    assert failures(check_concepts(good)) == []
    assert contrast("#1D1D1B", "#FFFFFF") > 15 and contrast("#777777", "#888888") < 1.5
    low = {"concepts": [concept(1, palette=[{"role": "primary", "hex": "#2F5BD3", "name": "b"}, {"role": "background", "hex": "#FFFFFF", "name": "w"},
                                            {"role": "text", "hex": "#DDDDDD", "name": "g"}])] + [concept(i) for i in (2, 3, 4)]}
    assert any("contrast" in p for p in failures(check_concepts(low)))
    same = {"concepts": [concept(1)] * 4}
    assert any("same name" in p for p in failures(check_concepts(same)))
    three = {"concepts": [concept(i) for i in (1, 2, 3)]}
    assert failures(check_concepts(three))[0].startswith("B01")


async def test_auto_designs_four_concepts_retries_on_check_failures_and_reuses_them(tmp_path):
    calls = []

    def script(call):
        calls.append(call.user)
        if len(calls) == 1:  # first answer has an unsafe logo: sent back with the problems
            return {"concepts": [concept(1, logo_svg='<svg viewBox="0 0 9 9"><script/></svg>')] + [concept(i) for i in (2, 3, 4)]}
        return {"concepts": [concept(i) for i in range(1, 5)]}

    store = store_with_urs(tmp_path)
    stage = B.BrandStage(GatewayCaller(R.gateway_with(script)))
    run = {"brand_mode": "auto"}
    ctx = TaskContext("run-b", TaskSpec("s3c", "S3c", B.DESIGNER), 1, None)
    out = await B.brand_executor(stage, store, run)(ctx)
    assert len(calls) == 2 and "<script>" in calls[1] and "AIMosaic" in calls[0]
    assert out.artifacts["brand"]["mode"] == "auto" and len(out.artifacts["brand"]["concepts"]) == 4
    assert "Choose one on the run page" in out.summary and "1. Concept 1" in out.summary
    store.write_artifact("brand", out.artifacts["brand"])
    again = await B.brand_executor(stage, store, run)(ctx)  # a rerun without new feedback does not pay again
    assert len(calls) == 2 and again.cost_usd == 0.0
    data = B.gate_data(out.artifacts["brand"])
    assert [c["n"] for c in data["concepts"]] == [1, 2, 3, 4] and data["concepts"][0]["logo"].startswith("data:image/svg+xml;base64,")


def test_choosing_a_concept_records_it_and_commits_the_files(tmp_path):
    from platform_core.workspace import Workspace

    store = store_with_urs(tmp_path)
    store.write_artifact("brand", {"mode": "auto", "concepts": [concept(i) for i in range(1, 5)]})
    finalize = B.finalize_on_approval(store)
    with pytest.raises(ValueError, match="no concept chosen"):
        finalize("S3c", GateDecision("approve", reviewer="po"))
    finalize("S3c", GateDecision("approve", reviewer="po", data={"concept": "3"}))
    approved = store.read_artifact("brand_approved")
    assert approved["concept"] == 3 and approved["name"] == "Concept 3"
    assert {f["path"] for f in approved["files"]} == {"logo.svg", "logo-mark.svg", "favicon.svg", "tokens.css", "brand.md", "brand.json"}
    assert "Chosen: concept 3" in (store.path / "docs" / "brand.md").read_text(encoding="utf-8")
    ws = Workspace(tmp_path / "app", tmp_path / "wt", "feature/x")
    ws.init_new("AIMosaic")
    written = B.publish_brand(store, ws, "apps/web/public/brand")
    assert "apps/web/public/brand/logo.svg" in written and "apps/web/public/brand/tokens.css" in written
    files = ws.git("ls-tree", "-r", "--name-only", "feature/x").splitlines()
    assert "apps/web/public/brand/favicon.svg" in files and "--brand-primary: #2F5BD3;" in (ws.repo / "apps/web/public/brand/tokens.css").read_text()
    assert B.publish_brand(store, ws, "apps/web/public/brand") == []  # unchanged: no second commit
    ctx = B.build_context(store, "apps/web/public/brand/")
    assert ctx["logo"] == "apps/web/public/brand/logo.svg" and ctx["palette"][0]["hex"] == "#2F5BD3"


async def test_manual_files_are_checked_shown_and_committed(tmp_path):
    from platform_core.workspace import Workspace

    brand_dir = tmp_path / "my-brand"
    (brand_dir / "fonts").mkdir(parents=True)
    (brand_dir / "logo.svg").write_text(concept(1)["logo_svg"], encoding="utf-8")
    (brand_dir / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)
    (brand_dir / "fonts" / "brand.woff2").write_bytes(b"wOF2")
    store = store_with_urs(tmp_path)
    ctx = TaskContext("run-b", TaskSpec("s3c", "S3c", B.DESIGNER), 1, None)
    asked = await B.brand_executor(B.BrandStage(GatewayCaller(R.gateway_with(lambda c: None))), store, {"brand_mode": "manual"})(ctx)
    assert asked.artifacts["brand"]["needs_location"] and "location box" in asked.summary
    out = await B.brand_executor(B.BrandStage(GatewayCaller(R.gateway_with(lambda c: None))), store,
                                 {"brand_mode": "manual", "brand_location": str(brand_dir)})(ctx)
    report = out.artifacts["brand"]
    assert [f["name"] for f in report["files"]] == ["fonts/brand.woff2", "logo.png", "logo.svg"] and not report["problems"]
    assert len(report["previews"]) == 2
    store.write_artifact("brand", {**report, "location": ""})  # the location is typed at the gate instead
    B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="po", data={"brand_location": str(brand_dir)}))
    ws = Workspace(tmp_path / "app", tmp_path / "wt", "feature/x")
    ws.init_new("AIMosaic")
    assert sorted(B.publish_brand(store, ws, "frontend/brand/")) == ["frontend/brand/fonts/brand.woff2", "frontend/brand/logo.png",
                                                                      "frontend/brand/logo.svg"]
    (brand_dir / "evil.svg").write_text('<svg viewBox="0 0 9 9"><script/></svg>', encoding="utf-8")
    (brand_dir / "notes.exe").write_bytes(b"MZ")
    _, problems = manual_files(brand_dir)
    assert any("evil.svg" in p and "script" in p for p in problems) and any("notes.exe" in p for p in problems)
    with pytest.raises(ValueError, match="cannot be used"):
        B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="po", data={"brand_location": str(brand_dir)}))


async def test_none_passes_through_and_documents_render(tmp_path):
    store = store_with_urs(tmp_path)
    out = await B.brand_executor(B.BrandStage(GatewayCaller(R.gateway_with(lambda c: None))), store, {})(
        TaskContext("run-b", TaskSpec("s3c", "S3c", B.DESIGNER), 1, None))
    assert out.artifacts["brand"] == {"mode": "none"} and "not part of this run" in out.summary
    md = B.render_markdown({"mode": "auto", "concepts": [concept(i) for i in range(1, 5)]})
    assert md.count("![logo") == 4 and "## 4. Concept 4" in md
    assert json.loads(B.concept_files(concept(2), "AIMosaic")[-1]["content"])["name"] == "Concept 2"


def test_the_run_page_choice_is_used_when_g_brand_is_approved_on_the_canvas(tmp_path):
    store = store_with_urs(tmp_path)
    store.write_artifact("brand", {"mode": "auto", "concepts": [concept(i) for i in range(1, 5)]})
    with pytest.raises(ValueError, match="no brand concept 7"):
        B.choose(store, 7)
    B.choose(store, 2, reviewer="po")
    assert B.page_data(store)["choice"]["concept"] == 2 and not B.page_data(store)["approved"]
    B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="langflow"))  # canvas Approve carries no data
    assert store.read_artifact("brand_approved")["concept"] == 2 and B.page_data(store)["approved"]
    with pytest.raises(ValueError, match="does not use your own brand files"):
        B.set_location(store, str(tmp_path))


def test_run_page_endpoints_and_none_passes_through(tmp_path):
    import threading
    import urllib.request

    from platform_core import gui_pipeline as N
    from platform_core.inbox.server import serve

    store = store_with_urs(tmp_path)
    assert N.skip_reason(store, "S3c", {"brand_mode": "none"}) and store.read_artifact("brand_approved")["mode"] == "none"
    assert N.skip_reason(store, "S3c", {"brand_mode": "auto"}) is None and N.skip_reason(store, "S4", {}) is None
    store.write_artifact("brand", {"mode": "auto", "concepts": [concept(i) for i in range(1, 5)]})
    server = serve(tmp_path / "runs", port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    try:
        status, page = call("/api/brand?run=run-b")
        assert status == 200 and page["brand_mode"] == "auto" and len(page["concepts"]) == 4 and page["concepts"][0]["logo"].startswith("data:")
        assert call("/api/brand/choose", {"run": "run-b", "concept": 9})[0] == 400
        status, out = call("/api/brand/choose", {"run": "run-b", "concept": 4, "reviewer": "po"})
        assert status == 200 and out["concept"] == 4 and store.load_state()["brand_choice"]["concept"] == 4
        assert call("/api/brand/location", {"run": "run-b", "location": "x"})[0] == 400  # not a manual run
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/outputs?run=run-b", timeout=5).read().decode()
        assert "brandChooser" in page and "/api/brand/choose" in page
    finally:
        server.shutdown()


# -- review fixes: SVG checks, stale choices, manual copies, publish confinement and records, manual walk limits --------------

def test_processing_instructions_and_animated_hrefs_are_refused():
    ok = '<?xml version="1.0" encoding="UTF-8"?>\n' + concept(1)["logo_svg"]
    assert svg_problems(ok, "logo") == []
    ns = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 9 9"'
    bad = {
        f'<?xml-stylesheet type="text/css" href="https://evil.example/x.css"?><svg {ns}/>': "processing instruction",
        f'<?xml version="1.0"?><?xml-stylesheet href="x.css"?><svg {ns}/>': "processing instruction",
        f'<svg {ns}><?php echo 1; ?></svg>': "processing instruction",
        f'<svg {ns}><a href="#a"><set attributeName="href" to="java&#9;script:alert(1)"/><rect/></a></svg>': "may not change href",
        f'<svg {ns}><image href="#a"><set attributeName="xlink:href" to="#b"/></image></svg>': "may not change href",
        f'<svg {ns}><image href="#a"><animate attributeName=" HREF " values="#a;#b"/></image></svg>': "may not change href",
        f'<svg {ns}><rect><animate attributeName="fill" values="red;https://evil.example/p.png"/></rect></svg>': "must point inside",
        f'<svg {ns}><rect><set attributeName="fill" to="//evil.example/p"/></rect></svg>': "must point inside",
        f'<svg {ns}><rect fill="java&#10;script:alert(1)"/></svg>': "script reference",
        f'<svg {ns}><rect style="fill:url( https://evil.example/x)"/></svg>': "external or script reference",
    }
    for svg, word in bad.items():
        assert any(word in p for p in svg_problems(svg, "x")), (svg, svg_problems(svg, "x"))
    fine = f'<svg {ns}><rect><animate attributeName="fill" values="#2F5BD3;#FFFFFF" dur="2s"/></rect></svg>'
    assert svg_problems(fine, "x") == []


async def test_new_concepts_clear_the_choice_and_a_choice_for_another_set_is_ignored(tmp_path):
    store = store_with_urs(tmp_path)
    first = {"mode": "auto", "concepts": [concept(i) for i in range(1, 5)]}
    store.write_artifact("brand", first)
    B.choose(store, 2, reviewer="po")
    assert B.page_data(store)["choice"]["concept"] == 2
    # another concept set replaces the artifact (e.g. written by an older version): the old choice is ignored
    store.write_artifact("brand", {"mode": "auto", "concepts": [concept(i, tagline=f"New {i}") for i in range(1, 5)]})
    assert B.page_data(store)["choice"] == {}
    with pytest.raises(ValueError, match="no concept chosen"):
        B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="langflow"))
    # Request Changes: the stage designs 4 new concepts and clears the choice
    store.write_artifact("brand", first)
    B.choose(store, 2, reviewer="po")
    stage = B.BrandStage(GatewayCaller(R.gateway_with(lambda c: {"concepts": [concept(i, idea=f"Other {i}") for i in range(1, 5)]})))
    ctx = TaskContext("run-b", TaskSpec("s3c", "S3c", B.DESIGNER), 1, "more playful please")
    out = await B.brand_executor(stage, store, {"brand_mode": "auto"})(ctx)
    assert store.load_state().get("brand_choice") is None
    store.write_artifact("brand", out.artifacts["brand"])
    assert B.page_data(store)["choice"] == {}
    with pytest.raises(ValueError, match="no concept chosen"):
        B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="langflow"))
    B.choose(store, 3)
    B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="langflow"))
    assert store.read_artifact("brand_approved")["concept"] == 3


def manual_folder(tmp_path):
    folder = tmp_path / "my-brand"
    folder.mkdir()
    (folder / "logo.svg").write_text(concept(1)["logo_svg"], encoding="utf-8")
    (folder / "guide.md").write_text("# Brand guide\n", encoding="utf-8")
    return folder


def approved_manual(tmp_path):
    folder = manual_folder(tmp_path)
    store = store_with_urs(tmp_path)
    store.write_artifact("brand", B.manual_report(str(folder)))
    B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="po"))
    return store, folder


def new_ws(tmp_path):
    from platform_core.workspace import Workspace

    ws = Workspace(tmp_path / "app", tmp_path / "wt", "feature/x")
    ws.init_new("AIMosaic")
    return ws


def test_manual_files_are_copied_at_approval_and_published_from_the_verified_copy(tmp_path):
    store, folder = approved_manual(tmp_path)
    approved = store.read_artifact("brand_approved")
    assert {f["path"]: f["copy"] for f in approved["files"]} == {"guide.md": "brand/guide.md", "logo.svg": "brand/logo.svg"}
    assert (store.path / "brand" / "logo.svg").read_text(encoding="utf-8") == concept(1)["logo_svg"]
    assert "Documents" in (store.path / "docs" / "brand.md").read_text(encoding="utf-8")
    # the source changes (or disappears) after approval: Build publishes the approved bytes
    (folder / "logo.svg").write_text('<svg viewBox="0 0 9 9"><script/></svg>', encoding="utf-8")
    (folder / "guide.md").unlink()
    ws = new_ws(tmp_path)
    assert sorted(B.publish_brand(store, ws, "brand/")) == ["brand/guide.md", "brand/logo.svg"]
    assert (ws.repo / "brand" / "logo.svg").read_text(encoding="utf-8") == concept(1)["logo_svg"]
    published = store.load_state()["brand_published"]
    assert published["files"] == ["brand/guide.md", "brand/logo.svg"] and published["commit"] == ws.git("rev-parse", "feature/x")
    assert B.build_context(store, "brand/")["files"] == ["brand/guide.md", "brand/logo.svg"]


def test_a_tampered_or_missing_copy_is_not_published(tmp_path):
    store, _ = approved_manual(tmp_path)
    (store.path / "brand" / "logo.svg").write_text('<svg viewBox="0 0 9 9"><script/></svg>', encoding="utf-8")
    ws = new_ws(tmp_path)
    assert B.publish_brand(store, ws, "brand/") == []
    assert not (ws.repo / "brand").exists() and "brand_published" not in store.load_state()
    assert B.build_context(store, "brand/") is None
    assert any(e.get("event") == "brand_not_published" and "sha256" in e["reason"] for e in store.events())
    (store.path / "brand" / "logo.svg").unlink()
    assert B.publish_brand(store, ws, "brand/") == []
    assert any("missing" in e.get("reason", "") for e in store.events())


@pytest.mark.parametrize("brand_dir", ["../outside/brand/", "{abs}", ".git/hooks/", "apps/../../escape/"])
def test_publish_brand_writes_only_inside_the_repository(tmp_path, brand_dir):
    store = store_with_urs(tmp_path)
    store.write_artifact("brand", {"mode": "auto", "concepts": [concept(i) for i in range(1, 5)]})
    B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="po", data={"concept": 1}))
    ws = new_ws(tmp_path)
    outside = tmp_path / "abs-brand"
    target = brand_dir.replace("{abs}", str(outside))
    assert B.publish_brand(store, ws, target) == []
    assert not outside.exists() and not (tmp_path / "outside").exists() and not (tmp_path / "escape").exists()
    assert not (ws.repo / ".git" / "hooks" / "logo.svg").exists()
    assert "brand_published" not in store.load_state() and B.build_context(store, target) is None
    assert any("outside the repository" in e.get("reason", "") for e in store.events())


def test_a_dirty_checkout_or_a_failed_commit_records_nothing(tmp_path):
    from platform_core.workspace import GitError

    store = store_with_urs(tmp_path)
    store.write_artifact("brand", {"mode": "auto", "concepts": [concept(i) for i in range(1, 5)]})
    B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="po", data={"concept": 1}))
    ws = new_ws(tmp_path)
    ws.git("checkout", "-q", ws.rules.integration)
    (ws.repo / "scratch.txt").write_text("work in progress", encoding="utf-8")
    assert B.publish_brand(store, ws, "brand/") == []
    assert "brand_published" not in store.load_state() and B.build_context(store, "brand/") is None
    assert any("uncommitted changes" in e.get("reason", "") for e in store.events())
    (ws.repo / "scratch.txt").unlink()
    git = ws.git

    def failing_commit(*args, **kw):
        if args[0] == "commit":
            raise GitError("git commit failed: hook refused")
        return git(*args, **kw)

    ws.git = failing_commit
    assert B.publish_brand(store, ws, "brand/") == []
    assert ws.git("branch", "--show-current") == ws.rules.integration and ws.git("status", "--porcelain") == ""
    assert not (ws.repo / "brand").exists() or not any((ws.repo / "brand").iterdir())
    assert "brand_published" not in store.load_state() and B.build_context(store, "brand/") is None
    ws.git = git
    assert "brand/logo.svg" in B.publish_brand(store, ws, "brand/")
    assert ws.git("branch", "--show-current") == ws.rules.integration
    ctx = B.build_context(store, "brand/")
    assert ctx["logo"] == "brand/logo.svg" and "brand/tokens.css" in ctx["files"]
    # a new approval (another concept) is not covered by the old brand_published
    B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="po", data={"concept": 2}))
    assert B.build_context(store, "brand/") is None


def test_manual_walk_stops_on_large_locations_and_skips_hidden_and_linked_files(tmp_path):
    from governance import brand_checks as C

    folder = manual_folder(tmp_path)
    (folder / ".private").mkdir()
    (folder / ".private" / "notes.txt").write_text("api key", encoding="utf-8")
    (folder / "sub" / ".git").mkdir(parents=True)
    (folder / "sub" / ".git" / "config.txt").write_text("x", encoding="utf-8")
    secret = tmp_path / "secret.txt"
    secret.write_text("password", encoding="utf-8")
    try:
        (folder / "linked.txt").symlink_to(secret)
    except OSError:  # no symlink privilege on this machine
        pass
    files, problems = manual_files(folder)
    assert [f.name for f in files] == ["guide.md", "logo.svg"] and not problems
    report = B.manual_report(str(folder))
    assert report["documents"] == ["guide.md"] and {f["name"]: f["kind"] for f in report["files"]}["logo.svg"] == "image"

    big = tmp_path / "big"
    big.mkdir()
    for i in range(C.MAX_FILES + 5):
        (big / f"f{i:03}.png").write_bytes(b"\x89PNG")
    files, problems = manual_files(big)
    assert files == [] and len(problems) == 1 and "location too large" in problems[0]

    bad = tmp_path / "bad"
    bad.mkdir()
    for i in range(C.MAX_PROBLEMS + 10):
        (bad / f"x{i:02}.exe").write_bytes(b"MZ")
    files, problems = manual_files(bad)
    assert files == [] and len(problems) == C.MAX_PROBLEMS + 1 and "location too large" in problems[-1]
    report = B.manual_report(str(bad))
    assert report["files"] == [] and report["problems"][-1].endswith("only your brand files")


def test_manual_total_size_limit_stops_the_walk(tmp_path, monkeypatch):
    from governance import brand_checks as C

    folder = tmp_path / "heavy"
    folder.mkdir()
    for i in range(4):
        (folder / f"p{i}.png").write_bytes(b"0" * 400)
    monkeypatch.setattr(C, "MAX_TOTAL", 1000)
    files, problems = manual_files(folder)
    assert files == [] and problems and "location too large" in problems[-1]


async def test_the_manual_card_uses_the_location_chosen_on_the_run_page(tmp_path):
    chosen = manual_folder(tmp_path)
    store = store_with_urs(tmp_path)
    store.write_artifact("brand", B.manual_report(""))
    B.set_location(store, str(chosen), reviewer="po")
    ctx = TaskContext("run-b", TaskSpec("s3c", "S3c", B.DESIGNER), 1, None)
    out = await B.brand_executor(B.BrandStage(GatewayCaller(R.gateway_with(lambda c: None))), store,
                                 {"brand_mode": "manual", "brand_location": str(tmp_path / "settings-folder")})(ctx)
    assert out.artifacts["brand"]["location"] == str(chosen) and "guide.md" in out.summary and "Documents" in out.summary
    store.write_artifact("brand", {**out.artifacts["brand"], "location": str(tmp_path / "settings-folder")})
    B.finalize_on_approval(store)("S3c", GateDecision("approve", reviewer="po"))
    doc = (store.path / "docs" / "brand.md").read_text(encoding="utf-8")
    assert str(chosen) in doc and "settings-folder" not in doc


def test_brand_identity_skill_names_only_inputs_the_stage_sends():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    text = (root / "skills" / "brand-identity" / "SKILL.md").read_text(encoding="utf-8")
    assert "<brand_name>" not in text and "<product>" in text and "<review_feedback>" in text
    assert "version: 1.0.1" in (root / "skills" / "brand-identity" / "skill.yaml").read_text(encoding="utf-8")
    assert "version: 1.0.1" in (root / "agents" / "a22-brand" / "skills.yaml").read_text(encoding="utf-8")
