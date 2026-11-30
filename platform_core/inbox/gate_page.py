"""One-gate decision page (GET /gate?id=<run>/<request>): opened from the gate's message in the Playground chat, it shows only
that gate with its inputs and buttons, so a phase gate (G-BE, G-REVIEW, E1, ...) is decided in one click from the chat."""

from .gate_cards import GATE_CARDS_JS

GATE_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Gate decision</title>
<style>
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e2e1dc;--accent:#2f5bd3;--ok:#1f7a4d;--warn:#a15c00;--bad:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#20201f;--ink:#ecebe7;--mute:#a3a29c;--line:#34332f;--accent:#86a6ff;--ok:#5fc48f;--warn:#e0a24a;--bad:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:760px;margin:auto;padding:20px 16px 40px}h1{font-size:20px;margin:0 0 4px}.meta{color:var(--mute);font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin:12px 0}
.top{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}.gate{font-weight:650;font-size:17px}
pre{white-space:pre-wrap;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;font-size:13px;overflow:auto;max-height:340px}
label{display:block;font-size:13px;color:var(--mute);margin:10px 0 3px}input,select,textarea{width:100%;padding:8px;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink);font:inherit}
textarea{min-height:60px}.btns{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
button{border:1px solid var(--line);background:var(--card);color:var(--ink);padding:8px 14px;border-radius:7px;cursor:pointer;font:inherit}
button.approve,button.accept,button.raise_budget{background:var(--accent);border-color:var(--accent);color:#fff}button.reject,button.stop{color:var(--bad)}
a{color:var(--accent)}.arts a{margin-right:10px;font-size:13px}.err{color:var(--bad);font-size:13px;margin-top:6px}
.done{background:var(--card);border:1px solid var(--ok);border-radius:10px;padding:16px;margin:12px 0}
</style></head><body>
<main><h1>Gate decision</h1><p class="meta" id="sub">Loading…</p><div id="slot"></div><p class="meta" id="links"></p></main>
<script>
const $ = (t, a = {}, ...kids) => { const e = document.createElement(t); Object.entries(a).forEach(([k, v]) => k === "text" ? e.textContent = v : e.setAttribute(k, v)); kids.forEach(k => e.append(k)); return e; };
""" + GATE_CARDS_JS + r"""
const id = new URLSearchParams(location.search).get("id") || "", runId = id.split("/")[0];
const links = document.getElementById("links"), slot = document.getElementById("slot"), sub = document.getElementById("sub");
links.append($("a", {href: `/outputs?run=${encodeURIComponent(runId)}&tab=approvals`, text: "Run page →"}), " · ", $("a", {href: "/", text: "Approval Inbox →"}));
function decided() {
  slot.innerHTML = ""; slot.append($("div", {class: "done", role: "status", text: "Decision recorded. The run continues; you can close this tab and go back to the Playground."}));
  sub.textContent = id;
}
(async () => {
  const items = await (await fetch("/api/pending")).json();
  const it = items.find(x => x.id === id);
  if (!it) { sub.textContent = `${id}: already decided, or no longer waiting (a stopped run asks again when it is resumed).`; return; }
  sub.textContent = `Run ${it.run_id}`;
  slot.append(gateCard(it, decided));
})().catch(e => { sub.textContent = "Could not load the gate: " + e.message; });
</script></body></html>"""
