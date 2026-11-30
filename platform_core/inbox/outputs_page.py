"""The Approval Inbox run page (/outputs?run=<id>): Langflow with a side bar that can be hidden or shown.

Langflow (the run's flow: canvas and Playground) fills the window. The side bar on the right has two tabs:
  Outputs    the run's stages (status, cost) and the selected stage's full document, diagrams drawn (Mermaid), tables full width
  Approvals  the run's progress, tokens and cost, and every gate of this run waiting for a decision, with its inputs and buttons
             (the same cards as the Approval Inbox)
  Live       the run's Playground messages, refreshed every few seconds (the Playground itself does not refresh for runs it
             did not start)
The header has Stop (now), Resume and Start fresh for the run (platform_core.run_control).
"Hide side bar" (or the tab on the right edge) folds it away and gives Langflow the whole width; the divider resizes it. Both
are remembered in this browser. Markdown comes from the agents, so it is sanitised (DOMPurify) before it is shown and Mermaid
runs in strict mode; without internet (no CDN) the documents are shown as plain text.
"""

from .gate_cards import GATE_CARDS_JS

OUTPUTS_PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Run outputs</title>
<style>
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e2e1dc;--accent:#2f5bd3;--ok:#1f7a4d;--warn:#a15c00;--bad:#b3261e;--code:#f1f0ec}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#20201f;--ink:#ecebe7;--mute:#a3a29c;--line:#34332f;--accent:#86a6ff;--ok:#5fc48f;--warn:#e0a24a;--bad:#ff8a80;--code:#2a2a28}}
*{box-sizing:border-box}html,body{height:100%}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;display:flex;flex-direction:column}
[hidden]{display:none!important}
header{display:flex;gap:12px;align-items:center;flex-wrap:wrap;padding:8px 16px;border-bottom:1px solid var(--line);background:var(--card)}
header h1{font-size:17px;margin:0}header .sp{flex:1}header select{padding:6px 8px;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink);font:inherit;max-width:260px}
header label{font-size:13px;color:var(--mute);display:flex;gap:6px;align-items:center}
button{border:1px solid var(--line);background:var(--card);color:var(--ink);padding:6px 12px;border-radius:7px;cursor:pointer;font:inherit}
a{color:var(--accent)}
.badge{display:inline-block;min-width:18px;padding:0 5px;margin-left:6px;border-radius:9px;background:var(--warn);color:#fff;font-size:11px;line-height:18px;text-align:center;font-weight:650}
.layout{flex:1;min-height:0;display:grid;grid-template-columns:minmax(0,1fr) 8px var(--side,44%)}
.layout.closed{grid-template-columns:minmax(0,1fr)}
#lf{min-width:0;position:relative}#lf iframe{width:100%;height:100%;border:0;background:#fff}
#lfnews{position:absolute;left:12px;right:12px;bottom:12px;z-index:2;display:flex;gap:8px;align-items:center;padding:8px 10px;border-radius:8px;
  background:#2f5bd3;color:#fff;font-size:13px;box-shadow:0 4px 16px rgba(0,0,0,.25)}#lfnews[hidden]{display:none}
#lfnews span{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#lfnews button{background:#fff;color:#111;border:0;border-radius:6px;padding:4px 8px;cursor:pointer}
#lfmsg{padding:40px 24px;color:var(--mute);max-width:560px}
#handle{cursor:col-resize;background:var(--line)}#handle:hover,#handle.drag{background:var(--accent)}
.dragging iframe{pointer-events:none}
#side{min-width:0;min-height:0;display:flex;flex-direction:column;background:var(--bg);container-type:inline-size;border-left:1px solid var(--line)}
.tabs{display:flex;gap:4px;padding:8px 10px 0;border-bottom:1px solid var(--line);background:var(--card)}
.tabs [role=tab]{border:1px solid transparent;border-bottom:none;border-radius:7px 7px 0 0;background:none;padding:6px 14px;color:var(--mute)}
.tabs [role=tab][aria-selected=true]{border-color:var(--line);background:var(--bg);color:var(--ink);font-weight:600;margin-bottom:-1px}
.tabs .sp{flex:1}.tabs .x{border:none;background:none;color:var(--mute);padding:4px 8px}
.panel{flex:1;min-height:0}
#edge{position:fixed;right:0;top:50%;transform:translateY(-50%);writing-mode:vertical-rl;border-radius:8px 0 0 8px;padding:12px 6px;background:var(--accent);border-color:var(--accent);color:#fff;z-index:5}
#out{display:grid;grid-template-columns:200px minmax(0,1fr);overflow:hidden}#doc,#ap,#live{overflow:auto}
@container (max-width:620px){#out{display:flex;flex-direction:column}#rail{flex:none;max-height:38%;border-right:none;border-bottom:1px solid var(--line)}#doc{flex:1;min-height:0}}
#rail{overflow:auto;border-right:1px solid var(--line);padding:10px;background:var(--card)}
#rail .need{color:var(--mute);font-size:13px;margin:0 0 6px}#rail .meta{font-size:13px;color:var(--mute)}
.pbar{height:8px;border-radius:4px;background:var(--line);overflow:hidden;margin:6px 0 10px}.pbar>i{display:block;height:100%;background:var(--accent)}
.st{display:flex;align-items:center;gap:8px;width:100%;text-align:left;border:1px solid transparent;background:none;padding:5px 8px;border-radius:7px;margin:1px 0}
.st:hover{background:var(--bg)}.st.sel{border-color:var(--accent);background:var(--bg)}
.st .dot{width:9px;height:9px;border-radius:50%;background:var(--line);flex:none}.st.done .dot{background:var(--ok)}.st.waiting .dot{background:var(--warn)}
.st .t{flex:1;font-size:14px}.st .c{font-size:12px;color:var(--mute);font-variant-numeric:tabular-nums}
.st.running .dot{background:var(--accent);animation:pulse 1.2s ease-in-out infinite}.st.failed .dot{background:var(--bad)}
.st.stopped .dot{background:var(--mute)}@keyframes pulse{50%{opacity:.35}}
@media (prefers-reduced-motion:reduce){.st.running .dot{animation:none}}
.st-detail{font-size:11.5px;color:var(--mute);margin:-2px 0 4px 25px}.st-act{color:var(--ink);margin-top:0}
.ctl{display:flex;gap:6px;align-items:center}.ctl button{padding:5px 10px;font-size:13px}.ctl .stop{color:var(--bad)}
#ctlmsg{font-size:12.5px;color:var(--mute);max-width:320px}#ctlmsg.err{color:var(--bad)}
#live{padding:10px 14px 60px}#live .msg{border-bottom:1px solid var(--line);padding:8px 0}#live .who{font-size:12px;color:var(--mute)}
#live .msg pre{white-space:pre-wrap}#live .msg table{border-collapse:collapse;font-size:12.5px}#live .msg td,#live .msg th{border:1px solid var(--line);padding:3px 6px}
#live .bar{display:flex;gap:8px;align-items:center;font-size:12.5px;color:var(--mute);margin-bottom:6px}
#doc{padding:16px 20px 60px;min-width:0}
#doc .head{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;color:var(--mute);font-size:13px;margin-bottom:6px}
#doc h1{font-size:21px;margin:.2em 0 .5em}#doc h2{font-size:17px;margin:1.4em 0 .5em}#doc h3{font-size:15px}
#doc table{border-collapse:collapse;margin:8px 0 14px;font-size:13px;width:100%}#doc th,#doc td{border:1px solid var(--line);padding:5px 8px;vertical-align:top;text-align:left}
#doc th{background:var(--bg)}#doc code{background:var(--code);padding:1px 4px;border-radius:4px;font-size:13px}
#doc pre{background:var(--code);padding:10px;border-radius:8px;overflow:auto}#doc pre code{background:none;padding:0}
#doc .mermaid{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px;overflow:auto;text-align:center}
#doc .plain{white-space:pre-wrap;font:13px/1.45 ui-monospace,Consolas,monospace}
#ap{padding:12px 14px 60px}#ap h2{font-size:15px;margin:14px 0 6px}
#ap .rc{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px;font-size:13px}
#ap .rc .id{font-weight:650;font-size:14px}#ap .rc .need{color:var(--mute);margin:2px 0 8px}#ap .rc .meta{color:var(--mute)}
#ap .chips{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:8px}#ap .chip{border:1px solid var(--line);border-radius:999px;padding:1px 7px;font-size:11px;color:var(--mute)}
#ap .chip.done{border-color:var(--ok);color:var(--ok)}#ap .chip.waiting{border-color:var(--warn);color:var(--warn)}
#ap .chip.running{border-color:var(--accent);color:var(--accent);font-weight:650}#ap .chip.failed{border-color:var(--bad);color:var(--bad)}
#ap .chip.stopped{border-style:dashed}
#ap .rc table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}#ap .rc td,#ap .rc th{padding:2px 4px;text-align:right;border-top:1px solid var(--line)}
#ap .rc td:first-child,#ap .rc th:first-child{text-align:left}#ap .rc th{color:var(--mute);font-weight:500}#ap .rc tr.total td{font-weight:650}
#ap .card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin:10px 0}
#ap .top{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}#ap .gate{font-weight:650;font-size:16px}#ap .meta{color:var(--mute);font-size:13px}
#ap pre{white-space:pre-wrap;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;font-size:13px;overflow:auto;max-height:300px}
#ap label{display:block;font-size:13px;color:var(--mute);margin:10px 0 3px}
#ap input,#ap select,#ap textarea{width:100%;padding:7px;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink);font:inherit}#ap textarea{min-height:56px}
#ap .btns{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}#ap .btns button{padding:7px 13px}
#ap button.approve,#ap button.accept,#ap button.raise_budget{background:var(--accent);border-color:var(--accent);color:#fff}#ap button.reject,#ap button.stop{color:var(--bad)}
#ap .arts a{margin-right:10px;font-size:13px}#ap .err{color:var(--bad);font-size:13px;margin-top:6px}
.empty{color:var(--mute);padding:24px 0;text-align:center}
.editbox{border:1px solid var(--line);border-radius:10px;padding:12px;margin:8px 0 16px;background:var(--card)}.editbox.failed{border-color:var(--bad)}
.editbox h3{margin:0 0 8px;font-size:15px}.editbox textarea{width:100%;box-sizing:border-box;margin:6px 0}.editbox .btns{display:flex;gap:8px;flex-wrap:wrap;margin:6px 0}
.editbox button.primary{background:var(--accent);border-color:var(--accent);color:#fff}.jsonedit{font-family:ui-monospace,Consolas,monospace;font-size:12.5px;line-height:1.45}
.brandbox{border:1px solid var(--line);border-radius:10px;padding:12px;margin:8px 0 16px;background:var(--card)}.brandbox h3{margin:0 0 10px;font-size:15px}
.brandgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:10px}
.brandcard{display:flex;flex-direction:column;gap:6px;border:1px solid var(--line);border-radius:8px;padding:10px;background:#fff;color:#1d1d1b}
.brandcard.chosen{outline:3px solid var(--accent)}.brandcard img{width:100%;height:72px;object-fit:contain}.brandcard .meta{color:#6b6b66}
.swatches{display:flex;gap:4px}.swatches i{width:18px;height:18px;border-radius:4px;border:1px solid rgba(0,0,0,.15)}
.brandpreview{max-height:96px;max-width:45%;margin:4px;background:#fff;border-radius:6px}.brandbox input{width:100%;margin:6px 0}
@media (max-width:760px){.layout,.layout.closed{grid-template-columns:minmax(0,1fr)}#lf,#handle{display:none}#edge{display:none}}
</style></head><body>
<header><h1>Run</h1>
<select id="run" aria-label="Run"></select>
<label><input type="checkbox" id="follow" checked> Follow the run</label>
<span class="ctl"><button id="c-stop" class="stop" type="button" title="Stop the run now; finished work is kept">Stop</button>
<button id="c-resume" type="button" title="Run the flow again with this Run ID; finished work is skipped">Resume</button>
<button id="c-fresh" type="button" title="A new run with the same need and settings, from S1">Start fresh</button>
<span id="ctlmsg" role="status"></span></span>
<span class="sp"></span>
<button id="toggle" type="button" aria-controls="side" aria-expanded="true">Hide side bar</button>
<a href="/">Approval Inbox</a></header>
<div class="layout" id="layout">
  <section id="lf" aria-label="Langflow"><div id="lfnews" role="status" hidden><span id="lfnewstext"></span>
      <button type="button" id="lfreload" title="Reload Langflow, then open the Playground again to see the new messages">Reload Langflow</button>
      <button type="button" id="lflive">Open Live tab</button><button type="button" id="lfdismiss" aria-label="Dismiss">✕</button></div>
    <iframe id="lfframe" title="Langflow" hidden></iframe>
    <p id="lfmsg">Langflow opens here once the run's flow is known (Run Settings records it, or run <code>python -m platform_core.langflow.setup</code>).</p></section>
  <div id="handle" role="separator" aria-orientation="vertical" aria-label="Resize the side bar"></div>
  <aside id="side" aria-label="Outputs and approvals">
    <div class="tabs" role="tablist">
      <button role="tab" id="tab-out" aria-controls="out" aria-selected="true" type="button">Outputs</button>
      <button role="tab" id="tab-ap" aria-controls="ap" aria-selected="false" type="button">Approvals<span class="badge" id="badge" hidden></span></button>
      <button role="tab" id="tab-live" aria-controls="live" aria-selected="false" type="button">Live</button>
      <span class="sp"></span><button class="x" id="close" type="button" title="Hide side bar" aria-label="Hide side bar">✕</button>
    </div>
    <section class="panel" id="out" role="tabpanel" aria-labelledby="tab-out"><nav id="rail" aria-label="Stages"><p class="empty">Loading…</p></nav><article id="doc"></article></section>
    <section class="panel" id="live" role="tabpanel" aria-labelledby="tab-live" hidden><div class="bar"><span id="livestate">Loading…</span>
      <label><input type="checkbox" id="livefollow" checked> Follow newest</label></div><div id="msgs"></div></section>
    <section class="panel" id="ap" role="tabpanel" aria-labelledby="tab-ap" hidden><div id="runcard"></div><h2>Waiting for a decision</h2><div id="gates"><p class="empty">Loading…</p></div></section>
  </aside>
</div>
<button id="edge" type="button" hidden aria-controls="side">Outputs · Approvals<span class="badge" id="edgebadge" hidden></span></button>
<script src="https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/dompurify@3.1.6/dist/purify.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.min.js"></script>
<script>
const $ = (t, a = {}, ...kids) => { const e = document.createElement(t); Object.entries(a).forEach(([k, v]) => k === "text" ? e.textContent = v : e.setAttribute(k, v)); kids.forEach(k => e.append(k)); return e; };
""" + GATE_CARDS_JS + r"""
const store = {get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }, set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }};
const params = new URLSearchParams(location.search);
let run = params.get("run") || "", selected = location.hash.slice(1), data = null, shown = "", lfLoaded = "";
const follow = document.getElementById("follow");
const dark = window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches;
const canRender = typeof marked !== "undefined" && typeof DOMPurify !== "undefined";
if (typeof mermaid !== "undefined") mermaid.initialize({startOnLoad: false, securityLevel: "strict", theme: dark ? "dark" : "default"});

function fillRuns(runs) {  // the run picker; its labels (each run's status) are kept current
  const sel = document.getElementById("run");
  const ids = runs.map(r => r.run_id).join(" ");
  if (sel.dataset.ids !== ids) {
    sel.innerHTML = ""; sel.dataset.ids = ids;
    for (const r of runs) sel.append($("option", {value: r.run_id}));
  }
  runs.forEach((r, i) => { const text = `${r.run_id} · ${r.status || ""}`; if (sel.options[i].textContent !== text) sel.options[i].textContent = text; });
  if (!run && runs.length) run = runs[0].run_id;
  if (sel.value !== run) sel.value = run;
}
async function loadRuns() {
  fillRuns(await (await fetch("/api/runs")).json());
  const sel = document.getElementById("run");
  sel.onchange = () => { run = sel.value; selected = ""; shown = ""; lfCount = -1; history.replaceState(null, "", `?run=${encodeURIComponent(run)}`); refresh(); };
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
    const st = String(s.status || ""), cls = ["done", "running", "failed", "stopped"].includes(st) ? st : st.startsWith("waiting") ? "waiting" : "";
    const b = $("button", {type: "button", class: `st ${cls}${s.id === selected ? " sel" : ""}`, title: st},
                $("span", {class: "dot"}), $("span", {class: "t", text: s.title}), $("span", {class: "c", text: s.usage ? "$" + s.usage.cost.toFixed(2) : ""}));
    b.onclick = () => { selected = s.id; follow.checked = false; history.replaceState(null, "", `?run=${encodeURIComponent(run)}#${s.id}`); renderRail(); renderDoc(); };
    rail.append(b);
    if (s.detail || cls === "running") rail.append($("div", {class: "st-detail", text: [cls === "running" ? "in progress" : "", s.detail].filter(Boolean).join(" · ")}));
    for (const a of s.activity || []) {  // sub-agent progress: each running task with its agent and skills
      const skills = (a.skills || []).map(k => `${k.state === "running" ? "⏳" : k.state === "done" ? "✓" : "✗"} ${k.skill}`).join("  ");
      rail.append($("div", {class: "st-detail st-act", title: `attempt ${a.attempt}, since ${String(a.since).slice(11, 19)} UTC`,
                           text: `▸ ${a.task} · ${a.agent}${a.attempt > 1 ? " (attempt " + a.attempt + ")" : ""}${skills ? " · " + skills : ""}`}));
    }
  }
}
let brandState = {run: "", typed: null, msg: "", report: null};  // the location box's text, message and last check: kept across re-renders
function brandMemo() { if (brandState.run !== run) brandState = {run, typed: null, msg: "", report: null}; return brandState; }
async function brandChooser(doc, seq) {  // S3c: choose one of the 4 logo and brand concepts, or give the folder of your own files
  const forRun = run;
  let b; try { b = await (await fetch(`/api/brand?run=${encodeURIComponent(forRun)}`)).json(); } catch (e) { return; }
  if (seq !== renderSeq || run !== forRun) return;  // another section (or run) was opened, or rendered again, during the fetch
  if (!b.ready || b.brand_mode === "none") return;
  const memo = brandMemo();
  const box = $("section", {class: "brandbox", "aria-label": "Logo and brand choice"}), msg = $("p", {class: "meta", role: "status"});
  const post = async (path, body) => {
    const res = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({run, reviewer, ...body})});
    const out = await res.json(); if (!res.ok) throw new Error(out.error || res.statusText); return out;
  };
  if (b.brand_mode === "auto") {
    box.append($("h3", {text: b.approved ? `Chosen: concept ${b.choice.concept || "?"} (approved at G-BRAND)` :
                              "Choose a concept, then Approve G-BRAND on the canvas"}));
    const grid = $("div", {class: "brandgrid"});
    for (const c of b.concepts || []) {
      const chosen = (b.choice || {}).concept === c.n;
      const card = $("div", {class: "brandcard" + (chosen ? " chosen" : "")});
      card.append($("img", {src: c.logo, alt: `Concept ${c.n} logo: ${c.name}`}), $("strong", {text: `${c.n}. ${c.name}`}),
                  $("span", {class: "meta", text: c.tagline}), $("span", {text: c.idea}));
      const sw = $("div", {class: "swatches"});
      for (const p of c.palette || []) { const i = $("i", {title: `${p.role} ${p.hex}`}); i.style.background = p.hex; sw.append(i); }
      card.append(sw);
      if (!b.approved) {
        const btn = $("button", {type: "button", "aria-pressed": String(chosen), text: chosen ? "Chosen" : "Choose"});
        btn.onclick = async () => { try { await post("/api/brand/choose", {concept: c.n}); shown = ""; renderDoc(); } catch (e) { msg.textContent = e.message; } };
        card.append(btn);
      }
      grid.append(card);
    }
    box.append(grid);
  } else {
    box.append($("h3", {text: b.approved ? "Your brand files (approved at G-BRAND)" : "Your logo and brand files, then Approve G-BRAND on the canvas"}));
    const chosen = (b.choice || {}).location || "";
    // the last check made here, while it is still the location in use: its files and previews are newer than the stage's
    const r = !b.approved && memo.report && memo.report.location === chosen && !memo.report.problems.length ? memo.report : b;
    for (const p of r.previews || []) box.append($("img", {src: p.src, alt: p.name, class: "brandpreview"}));
    if (r.files && r.files.length) box.append($("p", {class: "meta", text: r.files.map(f => f.name).join(", ")}));
    if (!b.approved) {
      const id = "brandloc";
      box.append($("label", {for: id, text: "Folder or file with your logo, icons, fonts or brand guide"}));
      const input = $("input", {id, type: "text", value: memo.typed !== null ? memo.typed : chosen || b.brand_location || ""});
      input.oninput = () => { memo.typed = input.value; };
      const btn = $("button", {type: "button", text: "Check and use these files"});
      btn.onclick = async () => {
        const location = input.value.trim(), forKey = shown;
        memo.typed = input.value;
        try { const res = await post("/api/brand/location", {location});
              if (memo !== brandState) return;  // another run was opened meanwhile
              memo.report = {...res, location};
              memo.msg = res.problems.length ? "Problems: " + res.problems.join("; ") : `${res.files.length} file(s) checked; approve G-BRAND to commit them.`;
              if (!res.problems.length) { memo.typed = null; if (shown === forKey) { shown = ""; renderDoc(); } return; }  // show the new files
        } catch (e) { if (memo !== brandState) return; memo.msg = e.message; }
        msg.textContent = memo.msg;  // a failed check keeps the typed path and its message: nothing is re-rendered
      };
      box.append(input, btn);
    }
    if (r === b && !chosen && (b.problems || []).length) msg.textContent = "Problems: " + b.problems.join("; ");
    if (memo.msg && !b.approved) msg.textContent = memo.msg;
  }
  box.append(msg);
  doc.append(box);
}
let renderSeq = 0;  // the latest renderDoc: an earlier one still awaiting a fetch stops instead of mixing into the new document
let editing = null;  // {run, stage}: the editor is open; the 4-second refresh leaves the section alone
async function stageEditor(doc, stage, seq) {  // edit and approve a waiting stage; fix and retry a failed one (agent or by hand)
  let st; try { st = await (await fetch(`/api/stage?run=${encodeURIComponent(run)}&stage=${stage}`)).json(); } catch (e) { return; }
  if (seq !== renderSeq || !st || (!st.editable && !st.failed)) return;
  const box = $("section", {class: "editbox" + (st.failed && !st.fixed ? " failed" : ""), "aria-label": `${stage} edit and fix`});
  const msg = $("p", {class: "meta", role: "status"});
  const post = async (path, body) => {
    const res = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({run, stage, reviewer, ...body})});
    const out = await res.json(); if (!res.ok) throw new Error(out.error || res.statusText); return out;
  };
  const done = (out, what) => {
    const a = out.approval;
    msg.textContent = `${what}.` + (a ? (a.approved ? ` ${a.gate} approved; the flow continues.` : ` ${a.hint}`) : ` Approve at ${st.gate} in the Playground to continue.`);
    editing = null; shown = ""; setTimeout(() => refresh(), 1500);
  };
  if (st.failed && !st.fixed) {
    box.append($("h3", {text: `${stage} failed: fix and retry`}), $("p", {text: st.error.slice(0, 1200)}));
    if (st.problems && st.problems.length) { const ul = $("ul"); st.problems.slice(0, 20).forEach(p => ul.append($("li", {text: p}))); box.append($("p", {class: "meta", text: "The last attempt still has these problems:"}), ul); }
    if (!st.editable) { box.append($("p", {class: "meta", text: st.reason})); doc.append(box); return; }
    const cid = `fixc-${stage}`;
    box.append($("label", {for: cid, text: "Comment for the fixer agent (optional)"}));
    const comment = $("textarea", {id: cid, rows: "2"});
    const fix = $("button", {type: "button", class: "primary", text: "Fix with agent"});
    const fixApprove = $("button", {type: "button", text: "Fix with agent and approve"});
    for (const [btn, approve] of [[fix, false], [fixApprove, true]]) btn.onclick = async () => {
      btn.disabled = true; msg.textContent = "The fixer agent is working (about a minute)…";
      try { const out = await post("/api/stage/fix", {comment: comment.value, approve});
            if (out.fixed) done(out, `Fixed by the agent ($${out.cost_usd.toFixed(2)}): ${out.changes.join("; ")}`);
            else msg.textContent = out.note || `Still not passing after the agent's tries ($${out.cost_usd.toFixed(2)}): ${out.problems.slice(0, 5).join("; ")}. Edit by hand or Rerun at the gate.`;
      } catch (e) { msg.textContent = e.message; } finally { btn.disabled = false; }
    };
    box.append(comment, $("div", {class: "btns"}, fix, fixApprove));
  } else if (st.editable) {
    box.append($("h3", {text: st.fixed ? `${stage} fixed: approve ${st.gate} to continue, or edit again` : `Edit ${stage} before approving ${st.gate}`}));
  } else { return; }
  const open = $("button", {type: "button", text: st.failed && !st.fixed ? "Edit by hand" : "Edit"});
  open.onclick = () => {
    editing = {run, stage}; open.hidden = true;
    const tid = `edit-${stage}`;
    const area = $("textarea", {id: tid, class: "jsonedit", spellcheck: "false", rows: "22"}); area.value = st.text;
    const save = $("button", {type: "button", class: "primary", text: "Save"});
    const saveApprove = $("button", {type: "button", text: "Save and approve"});
    const cancel = $("button", {type: "button", text: "Cancel"});
    for (const [btn, approve] of [[save, false], [saveApprove, true]]) btn.onclick = async () => {
      btn.disabled = true;
      try { done(await post("/api/stage/save", {text: area.value, approve}), "Saved: it passed the checks"); }
      catch (e) { msg.textContent = e.message; } finally { btn.disabled = false; }
    };
    cancel.onclick = () => { editing = null; shown = ""; renderDoc(); };
    box.append($("label", {for: tid, text: `${st.artifact} (JSON, checked with the same rules as the agents' output)`}), area,
               $("div", {class: "btns"}, save, saveApprove, cancel));
  };
  box.append(open, msg);
  doc.append(box);
}
async function renderDoc() {
  const s = data.sections.find(x => x.id === selected) || data.sections[0];
  const key = s.id + "\u0000" + s.markdown;
  if (key === shown) return;
  if (editing && editing.run === run && editing.stage === s.id) return;  // keep what is being typed across the refresh
  shown = key;
  const seq = ++renderSeq;
  const doc = document.getElementById("doc"); doc.innerHTML = "";
  const head = $("div", {class: "head"}, $("span", {text: s.title}));
  if (s.gate) head.append($("span", {text: "gate " + s.gate}));
  head.append($("span", {text: s.status || ""}));
  if (s.usage) head.append($("span", {text: `${s.usage.calls} calls · ${s.usage.input.toLocaleString()} in / ${s.usage.output.toLocaleString()} out · $${s.usage.cost.toFixed(2)}`}));
  doc.append(head);
  if (s.id === "S3c") { await brandChooser(doc, seq); if (seq !== renderSeq) return; }  // another section was opened meanwhile
  if (["S1", "S2", "S3", "S4", "S5"].includes(s.id)) { await stageEditor(doc, s.id, seq); if (seq !== renderSeq) return; }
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
function showLangflow() {
  if (!data || !data.langflow_url || lfLoaded === data.langflow_url) return;
  const frame = document.getElementById("lfframe");
  frame.src = data.langflow_url; frame.hidden = false; document.getElementById("lfmsg").hidden = true; lfLoaded = data.langflow_url;
}
async function refreshOutputs() {
  if (!run) { document.getElementById("rail").innerHTML = '<p class="empty">No runs yet.</p>'; return; }
  const res = await fetch(`/api/outputs?run=${encodeURIComponent(run)}`);
  const d = await res.json();
  if (!res.ok) { document.getElementById("rail").textContent = d.error || res.statusText; return; }
  data = d;
  if (follow.checked || !data.sections.some(s => s.id === selected)) selected = follow.checked ? latest() : data.sections[0].id;
  renderRail(); await renderDoc(); showLangflow();
}
async function refreshApprovals() {
  if (!run) return;
  const [runs, items] = await Promise.all([fetch("/api/runs").then(r => r.json()), fetch("/api/pending").then(r => r.json())]);
  fillRuns(runs);
  const mine = items.filter(it => it.run_id === run);
  for (const id of ["badge", "edgebadge"]) { const b = document.getElementById(id); b.textContent = String(mine.length); b.hidden = !mine.length; }
  const card = document.getElementById("runcard"), r = runs.find(x => x.run_id === run);
  card.innerHTML = ""; if (r) card.append(runCard(r, {links: false}), $("p", {}, $("a", {href: `/skills?run=${encodeURIComponent(run)}`, text: "Stack & skills →"})));
  const gates = document.getElementById("gates");
  if (document.activeElement && gates.contains(document.activeElement)) return;  // do not wipe what you are typing
  gates.innerHTML = "";
  if (!mine.length) { gates.append($("p", {class: "empty", text: "Nothing is waiting for a decision in this run."})); return; }
  for (const it of mine) gates.append(gateCard(it, refreshApprovals));
}
let liveCount = -1, lfCount = -1;
function langflowNews(d) {  // Langflow's Playground only updates by itself for runs started in it: say when it is behind
  const n = (d.messages || []).length, bar = document.getElementById("lfnews");
  if (d.error || !lfLoaded) return;
  if (lfCount < 0) { lfCount = n; return; }
  if (n <= lfCount) { bar.hidden = true; return; }
  const last = d.messages[n - 1];
  document.getElementById("lfnewstext").textContent = `${n - lfCount} new message(s) in this run since Langflow was loaded · latest: ` +
    `${last.sender_name || last.sender}: ${String(last.text).replace(/\s+/g, " ").slice(0, 140)}`;
  bar.hidden = false;
}
async function refreshLive() {
  if (!run) return;
  const res = await fetch(`/api/messages?run=${encodeURIComponent(run)}`);
  const d = await res.json();
  langflowNews(d);
  if (document.getElementById("live").hidden) return;
  document.getElementById("livestate").textContent = d.error ? d.error : `${d.messages.length} messages · updated ${new Date().toLocaleTimeString()}`;
  if (!d.messages || d.messages.length === liveCount) return;
  liveCount = d.messages.length;
  const box = document.getElementById("msgs"), panel = document.getElementById("live");
  box.innerHTML = "";
  for (const m of d.messages) {
    const body = $("div");
    if (canRender) body.innerHTML = DOMPurify.sanitize(marked.parse(m.text));  // Playground text from the agents: sanitised
    else { body.style.whiteSpace = "pre-wrap"; body.textContent = m.text; }
    box.append($("div", {class: "msg"}, $("div", {class: "who", text: `${m.sender_name || m.sender} · ${String(m.timestamp).slice(11, 19)}`}), body));
  }
  if (document.getElementById("livefollow").checked) panel.scrollTop = panel.scrollHeight;
}
const refresh = () => Promise.all([refreshOutputs().catch(() => {}), refreshApprovals().catch(() => {}), refreshLive().catch(() => {})]);
async function control(action, question) {
  if (!run || !confirm(question)) return;
  const msg = document.getElementById("ctlmsg"); msg.className = ""; msg.textContent = "…";
  try {
    const res = await fetch(`/api/run/${action}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({run, reviewer})});
    const out = await res.json(); if (!res.ok) throw new Error(out.error || res.statusText);
    if (action === "fresh") { msg.textContent = `Started ${out.run_id}`; run = out.run_id; await loadRuns(); history.replaceState(null, "", `?run=${encodeURIComponent(run)}`); }
    else msg.textContent = action === "stop" ? "Stopped" + (out.job_cancelled ? " (Langflow job cancelled)" : "") : "Resumed";
    liveCount = -1; shown = ""; await refresh();
  } catch (e) { msg.className = "err"; msg.textContent = e.message; }
}
document.getElementById("c-stop").onclick = () => control("stop", `Stop run ${run} now? Finished tasks and approvals are kept; Resume continues from here.`);
document.getElementById("c-resume").onclick = () => control("resume", `Resume run ${run}? Approved stages and finished tasks are skipped.`);
document.getElementById("c-fresh").onclick = () => control("fresh", `Start a new run from S1 with the same need and settings as ${run}?`);
function selectTab(id) {
  for (const [tab, panel] of [["tab-out", "out"], ["tab-ap", "ap"], ["tab-live", "live"]]) {
    const on = panel === id;
    document.getElementById(tab).setAttribute("aria-selected", String(on)); document.getElementById(panel).hidden = !on;
  }
  store.set("outputs-tab", id);
}
document.getElementById("tab-out").onclick = () => selectTab("out");
document.getElementById("tab-ap").onclick = () => selectTab("ap");
document.getElementById("tab-live").onclick = () => { selectTab("live"); liveCount = -1; refreshLive().catch(() => {}); };
const hideNews = () => { document.getElementById("lfnews").hidden = true; lfCount = -1; };
document.getElementById("lfreload").onclick = () => { document.getElementById("lfframe").src = lfLoaded; hideNews(); };
document.getElementById("lflive").onclick = () => { setSide(true); selectTab("live"); liveCount = -1; refreshLive().catch(() => {}); hideNews(); };
document.getElementById("lfdismiss").onclick = hideNews;
function setSide(open) {
  document.getElementById("layout").classList.toggle("closed", !open);
  document.getElementById("side").hidden = !open; document.getElementById("handle").hidden = !open;
  document.getElementById("edge").hidden = open;
  const t = document.getElementById("toggle"); t.textContent = open ? "Hide side bar" : "Show side bar"; t.setAttribute("aria-expanded", String(open));
  store.set("outputs-side", open ? "1" : "0");
}
document.getElementById("toggle").onclick = () => setSide(document.getElementById("side").hidden);
document.getElementById("close").onclick = () => setSide(false);
document.getElementById("edge").onclick = () => setSide(true);
follow.onchange = () => { if (follow.checked && data) { selected = latest(); renderRail(); renderDoc(); } };
const handle = document.getElementById("handle");
handle.addEventListener("pointerdown", e => {
  handle.setPointerCapture(e.pointerId); handle.classList.add("drag"); document.body.classList.add("dragging");
  const move = ev => { const pct = Math.min(75, Math.max(22, 100 * (window.innerWidth - ev.clientX) / window.innerWidth)); document.getElementById("layout").style.setProperty("--side", pct + "%"); };
  const up = () => { handle.removeEventListener("pointermove", move); handle.classList.remove("drag"); document.body.classList.remove("dragging");
                     store.set("outputs-side-width", document.getElementById("layout").style.getPropertyValue("--side")); };
  handle.addEventListener("pointermove", move); handle.addEventListener("pointerup", up, {once: true});
});
const savedWidth = store.get("outputs-side-width"); if (savedWidth) document.getElementById("layout").style.setProperty("--side", savedWidth);
if (selected) follow.checked = false;
selectTab(params.get("tab") === "approvals" ? "ap" : params.get("tab") === "live" ? "live" : ["ap", "live"].includes(store.get("outputs-tab")) ? store.get("outputs-tab") : "out");
setSide(store.get("outputs-side") !== "0");
(async () => { await loadRuns(); await refresh(); setInterval(refresh, 4000); })();
</script></body></html>
"""
