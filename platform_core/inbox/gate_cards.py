"""Browser code shared by the Approval Inbox (/) and the run page (/outputs): one gate card with its inputs and decision
buttons, and one run card with progress, stages, tokens and cost. Each page defines `$` (create an element) first.

gateCard(item, onDone)  a waiting gate: summary, artifacts, reviewer and comment, the inputs that gate needs, its buttons;
                        a decision is POSTed to /api/decide and onDone() runs after it is recorded
runCard(run, {links, controls})   a run from /api/runs: need, links, progress bar, stage chips, tokens and cost per stage,
                        and (controls) Stop / Resume / Start fresh
runControl(runId, action, onDone)  POST /api/run/<stop|resume|fresh> after a confirmation
"""

GATE_CARDS_JS = r"""
const fmt = n => Number(n || 0).toLocaleString();
let reviewer = ""; try { reviewer = localStorage.getItem("inbox-reviewer") || ""; } catch (e) {}
let fieldSeq = 0;
const DECISION_LABELS = {approve: "Approve", request_changes: "Request changes", reject: "Reject", raise_budget: "Raise budget", stop: "Stop",
                         send_back: "Send back to Build", accept: "Accept", retry: "Retry"};
const SEND_BACK_TO_BUILD = ["G-REVIEW", "G-TESTRUN"];  // E6 sends the Terraform plan back to the infra agent instead
const decisionLabel = (gate, a) => a === "send_back" && !SEND_BACK_TO_BUILD.includes(gate) ? "Send back (new plan)" : (DECISION_LABELS[a] || a.replace("_", " "));
function field(card, label, key, type = "text", opts) {
  const id = `gf-${++fieldSeq}`;  // the label names its field for screen readers
  card.append($("label", {text: label, for: id}));
  const el = opts ? $("select", {"data-k": key, id}, ...opts.map(o => $("option", {value: o, text: o}))) : (type === "area" ? $("textarea", {"data-k": key, id}) : $("input", {"data-k": key, type, id}));
  card.append(el); return el;
}
function gateCard(it, onDone) {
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
  if (it.gate === "G-STACK") c.append($("p", {}, $("a", {href: `/skills?run=${encodeURIComponent(it.run_id)}`, target: "_top", text: "Review and edit the stack and skills →"})));
  if (it.gate === "G-PLAN") field(c, "New build budget in USD (optional)", "budget_usd", "number");
  if (it.gate === "G-INTAKE") { field(c, "Correct the work type (optional)", "work_type", "text", ["", "new_development", "enhancement", "bug_fix", "hot_fix", "infra", "cicd"]); field(c, "Correct the branch name (optional)", "name"); }
  if (d.waivable && it.gate === "G-REVIEW") field(c, 'Waivers as JSON, e.g. {"F-003": "reason"} (major/minor only)', "waivers_json", "area");
  if (it.allowed.includes("raise_budget")) field(c, "Add how many USD", "amount", "number");
  if (it.allowed.includes("send_back") && SEND_BACK_TO_BUILD.includes(it.gate)) {
    const t = field(c, `Build tasks to redo if you send back (comma separated; build tasks: ${(d.build_tasks || []).join(", ") || "see the run plan"})`, "tasks");
    t.value = (d.suggested_tasks || []).join(", ");
    c.append($("p", {class: "meta", text: "Send back to Build rebuilds these components and runs Deliver again (costly). Request changes is cheaper: " +
                                          (it.gate === "G-TESTRUN" ? "the bug-fix agent tries again with your comment." : "the review runs again with your comment.")}));
  }
  if (it.gate === "G-TESTRUN" && !it.allowed.includes("approve")) c.append($("p", {class: "err", text: "Tests still fail, so this gate cannot be approved: request changes (more bug-fix rounds; say what to look at), send back to Build, or reject."}));
  const err = $("div", {class: "err"});
  const btns = $("div", {class: "btns"}, ...it.allowed.map(a => { const b = $("button", {class: a, type: "button", text: decisionLabel(it.gate, a)}); b.onclick = () => sendDecision(it, a, c, err, onDone); return b; }));
  c.append(btns, err);
  return c;
}
async function sendDecision(it, decision, card, err, onDone) {
  const data = {}; let comment = "", who = "";
  for (const el of card.querySelectorAll("[data-k]")) {
    const k = el.dataset.k, v = el.value.trim();
    if (k === "_reviewer") { who = v; continue; } if (k === "_comment") { comment = v; continue; } if (!v) continue;
    if (k === "waivers_json") { try { data.waivers = JSON.parse(v); } catch (e) { err.textContent = "Waivers must be JSON"; return; } continue; }
    if (k === "budget_usd" || k === "amount") { data[k] = Number(v); continue; }
    if (k === "tasks") { if (decision === "send_back") data.tasks = v.split(/[\s,]+/).filter(Boolean); continue; }
    const parts = k.split("."); let o = data; parts.slice(0, -1).forEach(p => o = o[p] = o[p] || {}); o[parts.at(-1)] = v;
  }
  try { localStorage.setItem("inbox-reviewer", who); } catch (e) {} reviewer = who;
  const res = await fetch("/api/decide", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({id: it.id, decision, reviewer: who, comment, data})});
  const out = await res.json(); if (!res.ok) { err.textContent = out.error; return; }
  card.remove(); onDone && onDone();
}
const CONTROL_QUESTIONS = {
  stop: id => `Stop run ${id} now? Finished tasks and approvals are kept; Resume continues from here.`,
  resume: id => `Resume run ${id}? Approved stages and finished tasks are skipped.`,
  fresh: id => `Start a new run from S1 with the same need and settings as ${id}?`,
};
async function runControl(runId, action, onDone) {
  if (!confirm(CONTROL_QUESTIONS[action](runId))) return null;
  const res = await fetch(`/api/run/${action}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({run: runId, reviewer})});
  const out = await res.json();
  if (!res.ok) { alert(out.error || res.statusText); return null; }
  onDone && onDone(out);
  return out;
}
function runCard(r, opts = {}) {
  const c = $("div", {class: "rc"});
  const pct = r.total ? Math.round(100 * r.done / r.total) : 0;
  c.append($("div", {class: "id", text: `${r.run_id} · ${r.work_type || ""}`}), $("div", {class: "need", text: r.need}));
  if (opts.links !== false) c.append($("div", {class: "links"}, $("a", {href: `/outputs?run=${encodeURIComponent(r.run_id)}`, text: "Outputs →"}),
                                                            $("a", {href: `/skills?run=${encodeURIComponent(r.run_id)}`, text: "Stack & skills →"})));
  c.append($("div", {class: "meta", text: `${r.done} of ${r.total} stages done (${pct}%) · ${r.status || ""}`}));
  if (opts.controls) {
    const mk = (action, label) => { const b = $("button", {type: "button", class: "mini " + action, text: label}); b.onclick = () => runControl(r.run_id, action, opts.onControl); return b; };
    c.append($("div", {class: "ctl"}, mk("stop", "Stop"), mk("resume", "Resume"), mk("fresh", "Start fresh")));
  }
  const bar = $("div", {class: "pbar", role: "progressbar", "aria-valuenow": String(pct), "aria-valuemin": "0", "aria-valuemax": "100"});
  const fill = $("i"); fill.style.width = pct + "%"; bar.append(fill); c.append(bar);
  c.append($("div", {class: "chips"}, ...r.stages.map(s => $("span", {class: "chip " + s.status, title: `${s.title}: ${s.status}${s.detail ? " · " + s.detail : ""}`, text: s.stage}))));
  const now = r.stages.find(s => ["running", "waiting", "failed", "stopped"].includes(s.status) && s.detail);
  if (now) c.append($("div", {class: "meta", text: `${now.title}: ${now.detail}`}));
  if (r.last_activity) c.append($("div", {class: "meta", text: `last LLM call ${r.last_activity.replace("T", " ")} UTC`}));
  const t = $("table"); t.append($("tr", {}, ...["Stage", "Calls", "In", "Out", "Cost"].map(h => $("th", {text: h}))));
  for (const u of r.usage) t.append($("tr", {}, $("td", {text: `${u.stage} ${u.title}`}), $("td", {text: fmt(u.calls)}), $("td", {text: fmt(u.input)}), $("td", {text: fmt(u.output)}), $("td", {text: "$" + u.cost.toFixed(2)})));
  const T = r.total_usage;
  t.append($("tr", {class: "total"}, $("td", {text: "Total"}), $("td", {text: fmt(T.calls)}), $("td", {text: fmt(T.input)}), $("td", {text: fmt(T.output)}), $("td", {text: "$" + T.cost.toFixed(2)})));
  c.append(t);
  return c;
}
"""
