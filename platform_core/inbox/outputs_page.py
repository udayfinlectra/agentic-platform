"""The Approval Inbox outputs page (/outputs?run=<id>): every output of a run next to the stage list, optionally beside Langflow.

Left: the run's progress and stages (status, cost); right: the selected stage's full document with diagrams drawn (Mermaid) and
tables at full width. "Split with Langflow" puts the Langflow editor of the run's flow on the left, so the Playground and the
outputs are on one screen. Markdown comes from the agents, so it is sanitised (DOMPurify) before it is shown and Mermaid runs in
strict mode; without internet (no CDN) the documents are shown as plain text.
"""

OUTPUTS_PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Run outputs</title>
<style>
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e2e1dc;--accent:#2f5bd3;--ok:#1f7a4d;--warn:#a15c00;--bad:#b3261e;--code:#f1f0ec}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#20201f;--ink:#ecebe7;--mute:#a3a29c;--line:#34332f;--accent:#86a6ff;--ok:#5fc48f;--warn:#e0a24a;--bad:#ff8a80;--code:#2a2a28}}
*{box-sizing:border-box}html,body{height:100%}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;display:flex;flex-direction:column}
[hidden]{display:none!important}
header{display:flex;gap:12px;align-items:center;flex-wrap:wrap;padding:10px 16px;border-bottom:1px solid var(--line);background:var(--card)}
header h1{font-size:17px;margin:0}header .sp{flex:1}header select{padding:6px 8px;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink);font:inherit;max-width:260px}
header label{font-size:13px;color:var(--mute);display:flex;gap:6px;align-items:center}
button{border:1px solid var(--line);background:var(--card);color:var(--ink);padding:6px 12px;border-radius:7px;cursor:pointer;font:inherit}button.on{background:var(--accent);border-color:var(--accent);color:#fff}
a{color:var(--accent)}
.layout{flex:1;min-height:0;display:grid;grid-template-columns:minmax(0,1fr)}
.layout.split{grid-template-columns:var(--left,48%) 8px minmax(0,1fr)}
#lf{min-width:0;border-right:1px solid var(--line)}#lf iframe{width:100%;height:100%;border:0;background:#fff}
#handle{cursor:col-resize;background:var(--line)}#handle:hover,#handle.drag{background:var(--accent)}
.dragging iframe{pointer-events:none}
#out{min-width:0;min-height:0;display:grid;grid-template-columns:250px minmax(0,1fr)}
@media (max-width:760px){#out{grid-template-columns:minmax(0,1fr)}#rail{max-height:200px}}
#rail{overflow:auto;border-right:1px solid var(--line);padding:12px;background:var(--card)}
#rail .need{color:var(--mute);font-size:13px;margin:0 0 6px}#rail .meta{font-size:13px;color:var(--mute)}
.pbar{height:8px;border-radius:4px;background:var(--line);overflow:hidden;margin:6px 0 10px}.pbar>i{display:block;height:100%;background:var(--accent)}
.st{display:flex;align-items:center;gap:8px;width:100%;text-align:left;border:1px solid transparent;background:none;padding:6px 8px;border-radius:7px;margin:1px 0}
.st:hover{background:var(--bg)}.st.sel{border-color:var(--accent);background:var(--bg)}
.st .dot{width:9px;height:9px;border-radius:50%;background:var(--line);flex:none}.st.done .dot{background:var(--ok)}.st.waiting .dot{background:var(--warn)}
.st .t{flex:1;font-size:14px}.st .c{font-size:12px;color:var(--mute);font-variant-numeric:tabular-nums}
#doc{overflow:auto;padding:18px 24px 60px;min-width:0}
#doc .head{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;color:var(--mute);font-size:13px;margin-bottom:6px}
#doc h1{font-size:22px;margin:.2em 0 .5em}#doc h2{font-size:18px;margin:1.4em 0 .5em}#doc h3{font-size:16px}
#doc table{border-collapse:collapse;margin:8px 0 14px;font-size:13.5px;width:100%}#doc th,#doc td{border:1px solid var(--line);padding:5px 8px;vertical-align:top;text-align:left}
#doc th{background:var(--bg)}#doc code{background:var(--code);padding:1px 4px;border-radius:4px;font-size:13px}
#doc pre{background:var(--code);padding:10px;border-radius:8px;overflow:auto}#doc pre code{background:none;padding:0}
#doc .mermaid{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px;overflow:auto;text-align:center}
#doc .plain{white-space:pre-wrap;font:13px/1.45 ui-monospace,Consolas,monospace}
.empty{color:var(--mute);padding:30px 0;text-align:center}
</style></head><body>
<header><h1>Run outputs</h1>
<select id="run" aria-label="Run"></select>
<label><input type="checkbox" id="follow" checked> Follow the run</label>
<span class="sp"></span>
<button id="split" type="button" aria-pressed="false" title="Langflow on the left, outputs on the right">Split with Langflow</button>
<a href="/">Approval Inbox</a></header>
<div class="layout" id="layout">
  <section id="lf" hidden><iframe id="lfframe" title="Langflow"></iframe></section>
  <div id="handle" hidden role="separator" aria-orientation="vertical" aria-label="Resize"></div>
  <section id="out"><nav id="rail" aria-label="Stages"><p class="empty">Loading…</p></nav><article id="doc"></article></section>
</div>
<script src="https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/dompurify@3.1.6/dist/purify.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.min.js"></script>
<script>
const $ = (t, a = {}, ...kids) => { const e = document.createElement(t); Object.entries(a).forEach(([k, v]) => k === "text" ? e.textContent = v : e.setAttribute(k, v)); kids.forEach(k => e.append(k)); return e; };
const store = {get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }, set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }};
const params = new URLSearchParams(location.search);
let run = params.get("run") || "", selected = location.hash.slice(1), data = null, shown = "", lfLoaded = "";
const follow = document.getElementById("follow");
const dark = window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches;
const canRender = typeof marked !== "undefined" && typeof DOMPurify !== "undefined";
if (typeof mermaid !== "undefined") mermaid.initialize({startOnLoad: false, securityLevel: "strict", theme: dark ? "dark" : "default"});

async function loadRuns() {
  const runs = await (await fetch("/api/runs")).json();
  const sel = document.getElementById("run"); sel.innerHTML = "";
  for (const r of runs) sel.append($("option", {value: r.run_id, text: `${r.run_id} · ${r.status || ""}`}));
  if (!run && runs.length) run = runs[0].run_id;
  sel.value = run;
  sel.onchange = () => { run = sel.value; selected = ""; shown = ""; history.replaceState(null, "", `?run=${encodeURIComponent(run)}`); refresh(); };
}
function latest() {  // the last stage with an output, else the overview
  const withOut = data.sections.filter(s => s.id !== "overview" && s.status !== "todo");
  return (withOut[withOut.length - 1] || data.sections[0]).id;
}
function renderRail() {
  const rail = document.getElementById("rail"); rail.innerHTML = "";
  const pct = data.total ? Math.round(100 * data.done / data.total) : 0;
  rail.append($("div", {text: data.run_id, style: "font-weight:650"}), $("p", {class: "need", text: data.need}));
  rail.append($("div", {class: "meta", text: `${data.done} of ${data.total} stages · ${data.status || ""} · $${data.total_usage.cost.toFixed(2)}`}));
  const bar = $("div", {class: "pbar", role: "progressbar", "aria-valuenow": String(pct), "aria-valuemin": "0", "aria-valuemax": "100"});
  const fill = $("i"); fill.style.width = pct + "%"; bar.append(fill); rail.append(bar);
  for (const s of data.sections) {
    const b = $("button", {type: "button", class: `st ${s.status === "done" ? "done" : String(s.status || "").startsWith("waiting") ? "waiting" : ""}${s.id === selected ? " sel" : ""}`},
                $("span", {class: "dot"}), $("span", {class: "t", text: s.title}), $("span", {class: "c", text: s.usage ? "$" + s.usage.cost.toFixed(2) : ""}));
    b.onclick = () => { selected = s.id; follow.checked = false; history.replaceState(null, "", `?run=${encodeURIComponent(run)}#${s.id}`); renderRail(); renderDoc(); };
    rail.append(b);
  }
}
async function renderDoc() {
  const s = data.sections.find(x => x.id === selected) || data.sections[0];
  const key = s.id + "\u0000" + s.markdown;
  if (key === shown) return;
  shown = key;
  const doc = document.getElementById("doc"); doc.innerHTML = "";
  const head = $("div", {class: "head"}, $("span", {text: s.title}));
  if (s.gate) head.append($("span", {text: "gate " + s.gate}));
  head.append($("span", {text: s.status || ""}));
  if (s.usage) head.append($("span", {text: `${s.usage.calls} calls · ${s.usage.input.toLocaleString()} in / ${s.usage.output.toLocaleString()} out · $${s.usage.cost.toFixed(2)}`}));
  doc.append(head);
  const body = $("div");
  if (canRender) {
    body.innerHTML = DOMPurify.sanitize(marked.parse(s.markdown));  // agent text: sanitised before it is shown
    const blocks = [...body.querySelectorAll("pre > code.language-mermaid")];
    for (const code of blocks) { const div = $("div", {class: "mermaid"}); div.textContent = code.textContent; code.parentElement.replaceWith(div); }
    doc.append(body);
    if (blocks.length && typeof mermaid !== "undefined") { try { await mermaid.run({nodes: body.querySelectorAll(".mermaid")}); } catch (e) {} }
  } else {
    body.className = "plain"; body.textContent = s.markdown; doc.append(body);
  }
}
async function refresh() {
  if (!run) { document.getElementById("rail").innerHTML = '<p class="empty">No runs yet.</p>'; return; }
  const res = await fetch(`/api/outputs?run=${encodeURIComponent(run)}`);
  const d = await res.json();
  if (!res.ok) { document.getElementById("rail").textContent = d.error || res.statusText; return; }
  data = d;
  if (follow.checked || !data.sections.some(s => s.id === selected)) selected = follow.checked ? latest() : data.sections[0].id;
  renderRail(); await renderDoc();
  if (isSplit() && lfLoaded !== data.langflow_url) { document.getElementById("lfframe").src = data.langflow_url; lfLoaded = data.langflow_url; }
}
const isSplit = () => document.getElementById("layout").classList.contains("split");
function setSplit(on) {
  const layout = document.getElementById("layout"), btn = document.getElementById("split");
  layout.classList.toggle("split", on); btn.classList.toggle("on", on); btn.setAttribute("aria-pressed", String(on));
  document.getElementById("lf").hidden = !on; document.getElementById("handle").hidden = !on;
  store.set("outputs-split", on ? "1" : "0");
  if (on && data && lfLoaded !== data.langflow_url) { document.getElementById("lfframe").src = data.langflow_url; lfLoaded = data.langflow_url; }
}
document.getElementById("split").onclick = () => setSplit(!isSplit());
follow.onchange = () => { if (follow.checked && data) { selected = latest(); renderRail(); renderDoc(); } };
const handle = document.getElementById("handle");
handle.addEventListener("pointerdown", e => {
  handle.setPointerCapture(e.pointerId); handle.classList.add("drag"); document.body.classList.add("dragging");
  const move = ev => { const pct = Math.min(80, Math.max(20, 100 * ev.clientX / window.innerWidth)); document.getElementById("layout").style.setProperty("--left", pct + "%"); };
  const up = () => { handle.removeEventListener("pointermove", move); handle.classList.remove("drag"); document.body.classList.remove("dragging");
                     store.set("outputs-left", document.getElementById("layout").style.getPropertyValue("--left")); };
  handle.addEventListener("pointermove", move); handle.addEventListener("pointerup", up, {once: true});
});
const savedLeft = store.get("outputs-left"); if (savedLeft) document.getElementById("layout").style.setProperty("--left", savedLeft);
if (selected) follow.checked = false;
(async () => { await loadRuns(); setSplit(store.get("outputs-split") === "1"); await refresh(); setInterval(() => refresh().catch(() => {}), 5000); })();
</script></body></html>
"""
