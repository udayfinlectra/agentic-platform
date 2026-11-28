"""Approval Inbox web page (blueprint §16.4) on http://127.0.0.1:7870 — standard library only, local only.

    python -m platform_core.inbox [--runs runs] [--port 7870]

GET  /                      the page: waiting gates grouped by run, with the inputs each gate needs
GET  /api/pending           waiting gate requests (JSON)
GET  /api/artifact?run=&name=   one artifact of a run (JSON), for reviewing before deciding
GET  /outputs?run=          every output of a run beside its stage list (optionally split with Langflow)
GET  /api/outputs?run=      the run's overview, prerequisites report and stage documents (Markdown, JSON)
POST /api/decide            {id, decision, reviewer, comment, data}
"""

from __future__ import annotations

import argparse
import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .gates import decide, pending
from .outputs_page import OUTPUTS_PAGE

NAME = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")  # no leading dot: no "..", no hidden files


def make_handler(runs_root: Path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # quiet
            return

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/":
                return self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            if url.path == "/api/pending":
                return self._json(200, pending(runs_root))
            if url.path == "/api/runs":  # side bar: progress, tokens and cost per stage
                from ..gui_pipeline import runs_overview

                return self._json(200, runs_overview(runs_root))
            if url.path == "/outputs":  # every output of a run, beside the stage list (or beside Langflow)
                return self._send(200, OUTPUTS_PAGE.encode("utf-8"), "text/html; charset=utf-8")
            if url.path == "/api/outputs":
                from ..gui_pipeline import run_outputs

                try:
                    store = self._store(parse_qs(url.query).get("run", [""])[0])
                except FileNotFoundError as exc:
                    return self._json(404, {"error": str(exc)})
                return self._json(200, run_outputs(runs_root, store.run_id))
            if url.path == "/skills":  # Stack & skills editor (G-STACK)
                return self._send(200, SKILLS_PAGE.encode("utf-8"), "text/html; charset=utf-8")
            if url.path == "/api/skills":
                from .. import overrides

                try:
                    store = self._store(parse_qs(url.query).get("run", [""])[0])
                except FileNotFoundError as exc:
                    return self._json(404, {"error": str(exc)})
                return self._json(200, {**overrides.listing(store), "edits": overrides.edits(store)[-20:],
                                        "experimental": overrides.experimental_choices(store)})
            if url.path == "/api/artifact":
                q = parse_qs(url.query)
                run, name = q.get("run", [""])[0], q.get("name", [""])[0]
                if not (NAME.match(run) and NAME.match(name)):
                    return self._json(400, {"error": "bad run or artifact name"})
                path = runs_root / run / "artifacts" / f"{name}.json"
                if not path.exists():
                    return self._json(404, {"error": "not found"})
                return self._send(200, path.read_bytes(), "application/json; charset=utf-8")
            return self._json(404, {"error": "not found"})

        def _store(self, run: str):
            from ..runstore import RunStore

            if not NAME.match(run or "") or not (runs_root / run / "state.json").exists():
                raise FileNotFoundError(f"run {run!r} not found")
            return RunStore(runs_root, run)

        def do_POST(self):
            path = urlparse(self.path).path
            if path not in ("/api/decide", "/api/skills/choices", "/api/skills/save", "/api/skills/revert"):
                return self._json(404, {"error": "not found"})
            if self.headers.get("Origin") not in (None, "null") and not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
                                                                                 self.headers.get("Origin", "")):
                return self._json(403, {"error": "cross-origin requests are refused"})
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 1_000_000)
                body = json.loads(self.rfile.read(length) or b"{}")
                if path == "/api/decide":
                    record = decide(runs_root, str(body["id"]), str(body["decision"]), str(body.get("reviewer", "")),
                                    str(body.get("comment", "")), body.get("data") if isinstance(body.get("data"), dict) else {})
                else:
                    from .. import overrides

                    store, reviewer = self._store(str(body.get("run", ""))), str(body.get("reviewer", "")).strip()
                    if not reviewer:
                        raise ValueError("reviewer is required")
                    if path == "/api/skills/choices":
                        record = overrides.apply_choices(store, body.get("choices") or {}, reviewer)
                    elif path == "/api/skills/save":
                        record = overrides.save_skill(store, str(body["name"]), str(body["text"]), reviewer, str(body.get("scope", "run")))
                    else:
                        record = {"reverted": overrides.revert_skill(store, str(body["name"]), reviewer)}
            except FileExistsError as exc:
                return self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
            except (KeyError, ValueError, FileNotFoundError) as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, record)

    return Handler


def serve(runs_root: str | Path = "runs", host: str = "127.0.0.1", port: int = 7870) -> ThreadingHTTPServer:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("the Approval Inbox only listens on this machine")
    return ThreadingHTTPServer((host, port), make_handler(Path(runs_root).resolve()))


def main() -> None:
    from ..envfile import load_env

    load_env()
    parser = argparse.ArgumentParser(description="Approval Inbox on http://127.0.0.1:7870")
    parser.add_argument("--runs", default="runs")
    parser.add_argument("--port", type=int, default=7870)
    args = parser.parse_args()
    server = serve(args.runs, port=args.port)
    print(f"Approval Inbox: http://127.0.0.1:{args.port}  (runs: {Path(args.runs).resolve()})  Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Approval Inbox</title>
<style>
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e2e1dc;--accent:#2f5bd3;--ok:#1f7a4d;--warn:#a15c00;--bad:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#20201f;--ink:#ecebe7;--mute:#a3a29c;--line:#34332f;--accent:#86a6ff;--ok:#5fc48f;--warn:#e0a24a;--bad:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
header{padding:20px 16px 8px;max-width:1320px;margin:auto}h1{font-size:20px;margin:0}header p{color:var(--mute);margin:4px 0 0}
.layout{max-width:1320px;margin:auto;padding:8px 16px 40px;display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:20px;align-items:start}
@media (max-width:960px){.layout{grid-template-columns:minmax(0,1fr)}}
main{min-width:0}.run{margin:18px 0 6px;color:var(--mute);font-size:13px;text-transform:uppercase;letter-spacing:.04em}
aside{position:sticky;top:12px;max-height:calc(100vh - 24px);overflow:auto}aside h2{font-size:15px;margin:8px 0}
.rc{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px;margin:0 0 10px;font-size:13px}
.rc .id{font-weight:650;font-size:14px}.rc .links{display:flex;gap:12px}.rc .need{color:var(--mute);margin:2px 0 8px}
.pbar{height:8px;border-radius:4px;background:var(--line);overflow:hidden;margin:4px 0 8px}.pbar>i{display:block;height:100%;background:var(--accent)}
.chips{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:8px}.chip{border:1px solid var(--line);border-radius:999px;padding:1px 7px;font-size:11px;color:var(--mute)}
.chip.done{border-color:var(--ok);color:var(--ok)}.chip.waiting{border-color:var(--warn);color:var(--warn)}
.rc table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}.rc td,.rc th{padding:2px 4px;text-align:right;border-top:1px solid var(--line)}
.rc td:first-child,.rc th:first-child{text-align:left}.rc th{color:var(--mute);font-weight:500}.rc tr.total td{font-weight:650}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin:10px 0}
.top{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}.gate{font-weight:650;font-size:17px}.meta{color:var(--mute);font-size:13px}
pre{white-space:pre-wrap;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;font-size:13px;overflow:auto;max-height:340px}
label{display:block;font-size:13px;color:var(--mute);margin:10px 0 3px}input,select,textarea{width:100%;padding:8px;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink);font:inherit}
textarea{min-height:60px}.row{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:8px}
.btns{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}button{border:1px solid var(--line);background:var(--card);color:var(--ink);padding:8px 14px;border-radius:7px;cursor:pointer;font:inherit}
button.approve,button.accept,button.raise_budget{background:var(--accent);border-color:var(--accent);color:#fff}button.reject,button.stop{color:var(--bad)}
a{color:var(--accent)}.arts a{margin-right:10px;font-size:13px}.err{color:var(--bad);font-size:13px;margin-top:6px}.empty{color:var(--mute);padding:30px 0;text-align:center}
</style></head><body>
<header><h1>Approval Inbox</h1><p>Gates waiting for a decision, grouped by run. Runs, progress, tokens and cost on the right. The page refreshes every few seconds.</p></header>
<div class="layout"><main id="list"><p class="empty">Loading…</p></main><aside id="side" aria-label="Runs: progress, tokens and cost"><h2>Runs</h2><p class="empty">Loading…</p></aside></div>
<script>
const $ = (t, a = {}, ...kids) => { const e = document.createElement(t); Object.entries(a).forEach(([k, v]) => k === "text" ? e.textContent = v : e.setAttribute(k, v)); kids.forEach(k => e.append(k)); return e; };
let reviewer = ""; try { reviewer = localStorage.getItem("inbox-reviewer") || ""; } catch (e) {}
function field(card, label, key, type = "text", opts) {
  card.append($("label", {text: label}));
  const el = opts ? $("select", {"data-k": key}, ...opts.map(o => $("option", {value: o, text: o}))) : (type === "area" ? $("textarea", {"data-k": key}) : $("input", {"data-k": key, type}));
  card.append(el); return el;
}
function render(items) {
  const list = document.getElementById("list");
  if (document.activeElement && list.contains(document.activeElement)) return;  // do not wipe what you are typing
  list.innerHTML = "";
  if (!items.length) { list.append($("p", {class: "empty", text: "Nothing is waiting for you."})); return; }
  let run = null;
  for (const it of items) {
    if (it.run_id !== run) { run = it.run_id; list.append($("div", {class: "run", text: `${run} · ${it.topic_branch || ""}`})); }
    const c = $("div", {class: "card"});
    c.append($("div", {class: "top"}, $("span", {class: "gate", text: it.gate}), $("span", {class: "meta", text: `${it.stage || "exception"} · round ${it.round} · asked ${it.asked_at}`})));
    c.append($("pre", {text: it.summary}));
    if (it.artifacts.length) c.append($("div", {class: "arts"}, ...it.artifacts.map(a => $("a", {href: `/api/artifact?run=${encodeURIComponent(it.run_id)}&name=${encodeURIComponent(a)}`, target: "_blank", rel: "noopener", text: a}))));
    const d = it.data || {};
    const r = field(c, "Reviewer", "_reviewer"); r.value = reviewer;
    field(c, it.gate === "E6" ? "Reason (required to accept)" : "Comment" + (d.waivable ? " (needed to accept a miss or waive)" : ""), "_comment", "area");
    (d.open_questions || d.missing_answers || []).forEach(q => field(c, `Answer for ${q}`, `answers.${q}`));
    (d.integrations || []).forEach(id => { ["provider", "data_shared", "cost"].forEach(f => field(c, `${id} ${f}`, `providers.${id}.${f}`)); });
    if (it.gate === "G-DELIVERY") {
      field(c, "Scope", "scope", "text", ["both", "infra", "cicd", "skip"]);
      const dflt = d.default_target || "local", avail = d.available_targets || ["local"];
      const t = field(c, "Deployment target", "target", "text", [dflt, ...(d.targets || ["local", "cloud"]).filter(x => x !== dflt)]);
      [...t.options].forEach(o => { if (!avail.includes(o.value)) { o.disabled = true; o.textContent += " (not available yet)"; } });
      t.value = dflt;
    }
    if (it.gate === "G-STACK") c.append($("p", {}, $("a", {href: `/skills?run=${encodeURIComponent(it.run_id)}`, text: "Review and edit the stack and skills →"})));
    if (it.gate === "G-PLAN") field(c, "New build budget in USD (optional)", "budget_usd", "number");
    if (it.gate === "G-INTAKE") { field(c, "Correct the work type (optional)", "work_type", "text", ["", "new_development", "enhancement", "bug_fix", "hot_fix", "infra", "cicd"]); field(c, "Correct the branch name (optional)", "name"); }
    if (d.waivable && it.gate === "G-REVIEW") field(c, 'Waivers as JSON, e.g. {"F-003": "reason"} (major/minor only)', "waivers_json", "area");
    if (it.allowed.includes("raise_budget")) field(c, "Add how many USD", "amount", "number");
    const err = $("div", {class: "err"});
    const btns = $("div", {class: "btns"}, ...it.allowed.map(a => { const b = $("button", {class: a, text: a.replace("_", " ")}); b.onclick = () => send(it, a, c, err); return b; }));
    c.append(btns, err); list.append(c);
  }
}
async function send(it, decision, card, err) {
  const data = {}; let comment = "", who = "";
  for (const el of card.querySelectorAll("[data-k]")) {
    const k = el.dataset.k, v = el.value.trim();
    if (k === "_reviewer") { who = v; continue; } if (k === "_comment") { comment = v; continue; } if (!v) continue;
    if (k === "waivers_json") { try { data.waivers = JSON.parse(v); } catch (e) { err.textContent = "Waivers must be JSON"; return; } continue; }
    if (k === "budget_usd" || k === "amount") { data[k] = Number(v); continue; }
    const parts = k.split("."); let o = data; parts.slice(0, -1).forEach(p => o = o[p] = o[p] || {}); o[parts.at(-1)] = v;
  }
  try { localStorage.setItem("inbox-reviewer", who); } catch (e) {} reviewer = who;
  const res = await fetch("/api/decide", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({id: it.id, decision, reviewer: who, comment, data})});
  const out = await res.json(); if (!res.ok) { err.textContent = out.error; return; }
  card.remove(); load();
}
const fmt = n => Number(n || 0).toLocaleString();
function renderRuns(runs) {
  const side = document.getElementById("side");
  side.innerHTML = ""; side.append($("h2", {text: "Runs"}));
  if (!runs.length) { side.append($("p", {class: "empty", text: "No runs yet."})); return; }
  for (const r of runs) {
    const c = $("div", {class: "rc"});
    const pct = r.total ? Math.round(100 * r.done / r.total) : 0;
    c.append($("div", {class: "id", text: `${r.run_id} · ${r.work_type || ""}`}), $("div", {class: "need", text: r.need}));
    c.append($("div", {class: "links"}, $("a", {href: `/outputs?run=${encodeURIComponent(r.run_id)}`, text: "Outputs →"}),
                                       $("a", {href: `/skills?run=${encodeURIComponent(r.run_id)}`, text: "Stack & skills →"})));
    c.append($("div", {class: "meta", text: `${r.done} of ${r.total} stages done (${pct}%) · ${r.status || ""}`}));
    const bar = $("div", {class: "pbar", role: "progressbar", "aria-valuenow": String(pct), "aria-valuemin": "0", "aria-valuemax": "100"});
    const fill = $("i"); fill.style.width = pct + "%"; bar.append(fill); c.append(bar);
    c.append($("div", {class: "chips"}, ...r.stages.map(s => $("span", {class: "chip " + s.status, title: `${s.title}: ${s.status}`, text: s.stage}))));
    const t = $("table"); t.append($("tr", {}, ...["Stage", "Calls", "In", "Out", "Cost"].map(h => $("th", {text: h}))));
    for (const u of r.usage) t.append($("tr", {}, $("td", {text: `${u.stage} ${u.title}`}), $("td", {text: fmt(u.calls)}), $("td", {text: fmt(u.input)}), $("td", {text: fmt(u.output)}), $("td", {text: "$" + u.cost.toFixed(2)})));
    const T = r.total_usage; const tr = $("tr", {class: "total"}, $("td", {text: "Total"}), $("td", {text: fmt(T.calls)}), $("td", {text: fmt(T.input)}), $("td", {text: fmt(T.output)}), $("td", {text: "$" + T.cost.toFixed(2)}));
    t.append(tr); c.append(t); side.append(c);
  }
}
async function load() {
  try { render(await (await fetch("/api/pending")).json()); } catch (e) {}
  try { renderRuns(await (await fetch("/api/runs")).json()); } catch (e) {}
}
load(); setInterval(load, 3000);
</script></body></html>
"""

SKILLS_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Stack and skills</title>
<style>
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e2e1dc;--accent:#2f5bd3;--ok:#1f7a4d;--warn:#a15c00;--bad:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#20201f;--ink:#ecebe7;--mute:#a3a29c;--line:#34332f;--accent:#86a6ff;--ok:#5fc48f;--warn:#e0a24a;--bad:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
.wrap{max-width:1100px;margin:auto;padding:20px 16px 60px}h1{font-size:20px;margin:0}h2{font-size:16px;margin:24px 0 8px}
.mute{color:var(--mute);font-size:13px}a{color:var(--accent)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:10px 0}
fieldset{border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin:10px 0;background:var(--card)}legend{font-weight:650;padding:0 6px}
.opts{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:4px 16px}
label.opt{display:flex;gap:8px;align-items:flex-start;padding:4px 0;cursor:pointer}label.opt input{margin-top:4px}
.tag{font-size:11px;border-radius:999px;padding:0 7px;border:1px solid var(--warn);color:var(--warn);margin-left:4px}
.tag.edited{border-color:var(--accent);color:var(--accent)}
textarea{width:100%;min-height:220px;padding:10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);font:13px/1.45 ui-monospace,Consolas,monospace}
input[type=text]{padding:8px;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink);font:inherit;width:260px}
button{border:1px solid var(--line);background:var(--card);color:var(--ink);padding:7px 13px;border-radius:7px;cursor:pointer;font:inherit}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px}
details{border-top:1px solid var(--line);padding:8px 0}summary{cursor:pointer;font-weight:600}.msg{font-size:13px;margin-left:8px}.err{color:var(--bad)}.ok{color:var(--ok)}
.warn{border:1px solid var(--warn);color:var(--warn);border-radius:8px;padding:8px 12px;margin:10px 0;font-size:14px}
[hidden]{display:none!important}.othertext{width:100%;max-width:640px;margin-top:8px}label.opt.auto span{font-style:italic}
</style></head><body><div class="wrap">
<p class="mute"><a href="/">← Approval Inbox</a></p>
<h1>Stack and skills <span id="run" class="mute"></span></h1>
<p class="mute">Pick the stack with the radio buttons and checkboxes, and edit any skill. Changes apply to this run only unless you save a skill
to the catalog. Approve G-STACK (Langflow Playground or the Inbox) when it is right; the architect and every later agent then use it.</p>
<div class="row"><label class="mute" for="who">Reviewer</label><input id="who" type="text" autocomplete="name"></div>
<h2>Application type, domain and stack</h2><div id="warn"></div><form id="stack"></form>
<div class="row"><button class="primary" id="savestack" type="button">Apply domain and stack choices</button><span id="stackmsg" class="msg"></span></div>
<h2>Skills by stage</h2><div id="skills"></div>
<h2>Recent changes</h2><div id="edits" class="card mute">-</div>
</div>
<script>
const run = new URLSearchParams(location.search).get("run") || "";
const $ = (t, a = {}, ...kids) => { const e = document.createElement(t); Object.entries(a).forEach(([k, v]) => k === "text" ? e.textContent = v : e.setAttribute(k, v)); kids.forEach(k => e.append(k)); return e; };
const who = document.getElementById("who");
try { who.value = localStorage.getItem("inbox-reviewer") || ""; } catch (e) {}
who.onchange = () => { try { localStorage.setItem("inbox-reviewer", who.value.trim()); } catch (e) {} };
document.getElementById("run").textContent = "· run " + run;
async function post(url, body) {
  const res = await fetch(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({run, reviewer: who.value.trim(), ...body})});
  const out = await res.json(); if (!res.ok) throw new Error(out.error || res.statusText); return out;
}
function renderStack(d) {
  const form = document.getElementById("stack"); form.innerHTML = "";
  const warn = document.getElementById("warn"); warn.innerHTML = "";
  if ((d.experimental || []).length) warn.append($("div", {class: "warn", text: "Experimental choices: " + d.experimental.join("; ") + ". The agents are instructed for them, but some automated checks or the test run may not cover them yet."}));
  for (const g of d.options) {
    const fs = $("fieldset", {"data-group": g.key}); fs.append($("legend", {text: g.label + (g.type === "checkbox" ? " (pick any)" : "")}));
    if (g.when && g.when.app_type) fs.dataset.apps = g.when.app_type.join(" ");
    if (g.note) fs.append($("p", {class: "mute", text: g.note}));
    const box = $("div", {class: "opts"});
    const current = d.choices[g.key];
    const otherText = $("input", {type: "text", class: "othertext", "data-other": g.key, maxlength: "300",
                                  placeholder: `Describe your ${g.label.toLowerCase()} choice`, "aria-label": `${g.label}: other, describe`});
    otherText.value = ((d.choices.other || {})[g.key]) || "";
    const syncOther = () => {
      const on = !!form.querySelector(`input[name="${g.key}"][value="other"]:checked`);
      otherText.hidden = !on; if (on) otherText.focus();
    };
    for (const o of g.options) {
      const id = `${g.key}-${o.key}`;
      const input = $("input", {type: g.type === "radio" ? "radio" : "checkbox", name: g.key, value: o.key, id});
      if (g.type === "radio" ? current === o.key : (current || []).includes(o.key)) input.checked = true;
      input.addEventListener("change", syncOther);
      if (g.key === "app_type") input.addEventListener("change", applyAppType);
      const lab = $("label", {class: "opt", for: id}, input, $("span", {text: o.label}));
      if (o.when && o.when.app_type) lab.dataset.apps = o.when.app_type.join(" ");
      if (o.key === "auto") lab.classList.add("auto");
      if (o.support === "experimental") lab.querySelector("span").append($("span", {class: "tag", text: "experimental"}));
      box.append(lab);
    }
    fs.append(box, otherText); form.append(fs);
    otherText.hidden = !(g.type === "radio" ? current === "other" : (current || []).includes("other"));
  }
  applyAppType();
}
// Groups and options carry data-apps (the application types they are for); the others are hidden and not sent.
function appType() {
  const v = (document.querySelector('input[name="app_type"]:checked') || {}).value || "web";
  return v === "other" ? "web" : v;
}
const fits = (el, app) => !el.dataset.apps || el.dataset.apps.split(" ").includes(app);
function applyAppType() {
  const app = appType();
  for (const fs of document.querySelectorAll("#stack fieldset")) {
    fs.hidden = !fits(fs, app);
    const g = window.__data.options.find(x => x.key === fs.dataset.group);
    for (const lab of fs.querySelectorAll("label.opt")) {
      lab.hidden = !fits(lab, app);
      const input = lab.querySelector("input");
      if (lab.hidden && input.checked) {  // a choice that does not exist for this application type falls back to the default
        input.checked = false;
        const fallback = g && g.type === "radio" && fs.querySelector(`input[value="${g.default}"]`);
        if (fallback) fallback.checked = true;
      }
    }
  }
}
function renderSkills(d) {
  const root = document.getElementById("skills"); root.innerHTML = "";
  const stages = ["S2 URS", "S3 Requirements", "S4 Architecture", "S5 Plan", "Build", "Delivery", "Release"];
  for (const st of stages) {
    const list = d.skills.filter(s => s.stages.includes(st)); if (!list.length) continue;
    const card = $("div", {class: "card"}); card.append($("strong", {text: st}));
    for (const s of list) {
      const det = $("details"); const sum = $("summary", {text: `${s.name} @${s.version}`});
      if (s.edited) sum.append($("span", {class: "tag edited", text: "edited for this run"}));
      sum.append($("span", {class: "mute", text: "  · " + s.agents.join(", ")}));
      const ta = $("textarea", {"aria-label": `${s.name} instructions`}); ta.value = s.text;
      const msg = $("span", {class: "msg"});
      const save = $("button", {class: "primary", type: "button", text: "Save for this run"});
      const cat = $("button", {type: "button", text: "Save to catalog (all runs)"});
      const rev = $("button", {type: "button", text: "Revert to catalog"});
      save.onclick = () => act(() => post("/api/skills/save", {name: s.name, text: ta.value, scope: "run"}), msg, "Saved for this run");
      cat.onclick = () => act(() => post("/api/skills/save", {name: s.name, text: ta.value, scope: "catalog"}), msg, "Saved to the catalog (version bumped)");
      rev.onclick = () => act(() => post("/api/skills/revert", {name: s.name}), msg, "Reverted");
      det.append(sum, ta, $("div", {class: "row"}, save, cat, rev, msg)); card.append(det);
    }
    root.append(card);
  }
}
function renderEdits(d) {
  const box = document.getElementById("edits");
  box.textContent = (d.edits || []).slice().reverse().map(e => `${e.at} · ${e.reviewer} · ${e.kind}${e.skill ? " " + e.skill : ""}${e.scope ? " (" + e.scope + ")" : ""}`).join("\n") || "-";
  box.style.whiteSpace = "pre-wrap";
}
async function act(fn, msg, okText) {
  msg.className = "msg"; msg.textContent = "…";
  try { await fn(); msg.className = "msg ok"; msg.textContent = okText; await load(); } catch (e) { msg.className = "msg err"; msg.textContent = e.message; }
}
document.getElementById("savestack").onclick = () => {
  const d = window.__data; const choices = {other: {}};
  for (const g of d.options) {
    if (document.querySelector(`fieldset[data-group="${g.key}"]`).hidden) continue;  // not for this application type
    const picked = [...document.querySelectorAll(`input[name="${g.key}"]:checked`)].filter(i => !i.closest("label").hidden).map(i => i.value);
    choices[g.key] = g.type === "radio" ? picked[0] : picked;
    if (picked.includes("other")) choices.other[g.key] = document.querySelector(`input[data-other="${g.key}"]`).value.trim();
  }
  act(() => post("/api/skills/choices", {choices}), document.getElementById("stackmsg"), "Domain and stack applied for this run");
};
async function load() {
  const res = await fetch(`/api/skills?run=${encodeURIComponent(run)}`); const d = await res.json();
  if (!res.ok) { document.getElementById("stack").textContent = d.error; return; }
  window.__data = d; renderStack(d); renderSkills(d); renderEdits(d);
}
load();
</script></body></html>
"""

if __name__ == "__main__":
    main()
