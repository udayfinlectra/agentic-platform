"""Approval Inbox web page (blueprint §16.4) on http://127.0.0.1:7870 — standard library only, local only.

    python -m platform_core.inbox [--runs runs] [--port 7870]

GET  /                      the page: waiting gates grouped by run, with the inputs each gate needs
GET  /api/pending           waiting gate requests (JSON)
GET  /api/artifact?run=&name=   one artifact of a run (JSON), for reviewing before deciding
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

        def do_POST(self):
            if urlparse(self.path).path != "/api/decide":
                return self._json(404, {"error": "not found"})
            if self.headers.get("Origin") not in (None, "null") and not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
                                                                                 self.headers.get("Origin", "")):
                return self._json(403, {"error": "cross-origin requests are refused"})
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 1_000_000)
                body = json.loads(self.rfile.read(length) or b"{}")
                record = decide(runs_root, str(body["id"]), str(body["decision"]), str(body.get("reviewer", "")),
                                str(body.get("comment", "")), body.get("data") if isinstance(body.get("data"), dict) else {})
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
header{padding:20px 16px 8px;max-width:980px;margin:auto}h1{font-size:20px;margin:0}header p{color:var(--mute);margin:4px 0 0}
main{max-width:980px;margin:auto;padding:8px 16px 40px}.run{margin:18px 0 6px;color:var(--mute);font-size:13px;text-transform:uppercase;letter-spacing:.04em}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin:10px 0}
.top{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}.gate{font-weight:650;font-size:17px}.meta{color:var(--mute);font-size:13px}
pre{white-space:pre-wrap;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;font-size:13px;overflow:auto;max-height:340px}
label{display:block;font-size:13px;color:var(--mute);margin:10px 0 3px}input,select,textarea{width:100%;padding:8px;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink);font:inherit}
textarea{min-height:60px}.row{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:8px}
.btns{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}button{border:1px solid var(--line);background:var(--card);color:var(--ink);padding:8px 14px;border-radius:7px;cursor:pointer;font:inherit}
button.approve,button.accept,button.raise_budget{background:var(--accent);border-color:var(--accent);color:#fff}button.reject,button.stop{color:var(--bad)}
a{color:var(--accent)}.arts a{margin-right:10px;font-size:13px}.err{color:var(--bad);font-size:13px;margin-top:6px}.empty{color:var(--mute);padding:30px 0;text-align:center}
</style></head><body>
<header><h1>Approval Inbox</h1><p>Gates waiting for a decision, grouped by run. The page refreshes every few seconds.</p></header>
<main id="list"><p class="empty">Loading…</p></main>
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
async function load() { try { render(await (await fetch("/api/pending")).json()); } catch (e) {} }
load(); setInterval(load, 3000);
</script></body></html>
"""

if __name__ == "__main__":
    main()
