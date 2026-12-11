"use strict";
/* Argus Autopilot page: the work Argus does on its own, in five tabs.
   Goals (long-running, step by step, with budgets, review and goal teams), Watches (what Argus keeps an eye on, and
   its alerts), Evidence (claims, confidence and conflicts), Skill factory (drafted skills, tested and approved by
   you) and Models (which model does which kind of step, and what it costs).
   Uses helpers from app.js (h, icon, api, toast, modal, renderMd, $) and team.js (T, pageHead, agentName, ago, unchanged). */

const AP = { tab: store.get("apTab", "goals"), goal: null, showQuiet: false, subject: "" };
const AP_TABS = [["goals", "Goals", "target"], ["watches", "Watches", "radar"], ["evidence", "Evidence", "shield"],
  ["factory", "Skill factory", "sparkles"], ["models", "Models", "cpu"]];
const GOAL_ST = { planning: ["Planning", "running"], active: ["Working", "running"], waiting: ["Waiting", "ask"],
  needs_you: ["Needs you", "ask"], paused: ["Paused", "muted-pill"], done: ["Done", "allow"], failed: ["Failed", "deny"],
  cancelled: ["Cancelled", "muted-pill"] };
const STEP_IC = { todo: "clock", queued: "clock", running: "activity", review: "users", waiting: "bell", done: "check",
  failed: "alert", skipped: "x" };

function apOpen(tab, goal) { AP.tab = tab; store.set("apTab", tab); if (goal) AP.goal = goal; showView("autopilot"); }
window.apOpen = apOpen;

async function renderAutopilot(soft) {
  const page = $("page");
  const tabs = h("div", { class: "seg" }, ...AP_TABS.map(([k, l, ic]) => h("button", { class: AP.tab === k ? "on" : "",
    onclick: () => { AP.tab = k; store.set("apTab", k); renderAutopilot(); } }, icon(ic, "sm"), " " + l)));
  const fn = { goals: apGoals, watches: apWatches, evidence: apEvidence, factory: apFactory, models: apModels }[AP.tab] || apGoals;
  const body = await fn(soft);
  if (body === null || T.view !== "autopilot") return;  // unchanged, or you moved on
  page.replaceChildren(h("div", { class: "page-inner" },
    pageHead("Autopilot", "What Argus works on by itself: goals over days, watches, evidence, new skills and the models behind them.", tabs),
    body));
}
const pill = (st, map) => { const [l, c] = (map || GOAL_ST)[st] || [st, "muted-pill"]; return h("span", { class: "pilltag " + c, text: l }); };
const apEmpty = (ic, title, text, ...btns) => h("div", { class: "empty" }, icon(ic, "lg"), h("b", { text: title }), h("span", { text }), ...btns);
const apField = (label, el, hint) => h("div", { class: "field" }, h("label", { text: label }), el, hint ? h("small", { class: "hint muted", text: hint }) : null);
const apCheck = (label, title) => { const i = h("input", { type: "checkbox" }); return [i, h("label", { class: "ap-check", title: title || "" }, i, h("span", { text: label }))]; };
async function apPost(path, body, okMsg) {
  const r = await api(path, { method: "POST", body: body || {} });
  if (r.error) { toast(r.error, true); return null; }
  if (okMsg) toast(okMsg);
  return r;
}

// ---------------------------------------------------------------- goals
async function apGoals(soft) {
  const d = await api("/api/goals");
  if (unchanged("ap-goals", d, soft)) return null;
  const goals = d.goals || [];
  if (!AP.goal || !goals.find(g => g.id === AP.goal)) AP.goal = goals[0]?.id || null;
  const add = h("button", { class: "btn primary", onclick: apNewGoal }, icon("plus", "sm"), "New goal");
  if (!goals.length) return h("div", {}, h("div", { class: "ap-bar" }, h("span", { class: "spacer" }), add),
    apEmpty("target", "No goals yet", "A goal is work that takes many steps and maybe days: \"win 3 design-agency clients this month\", \"prepare the Q3 board pack\". Argus plans it, hands each step to a teammate, checks the work, and picks up after a restart or a usage limit.", add));
  const list = h("div", { class: "br-list" }, ...goals.map(g => h("button", { class: "br-item" + (g.id === AP.goal ? " active" : ""),
    onclick: () => { AP.goal = g.id; T.sig["ap-goals"] = ""; renderAutopilot(); } },
    h("span", { class: "gr-ic" }, icon("target", "sm")),
    h("span", { class: "br-item-main" }, h("b", { text: g.title }),
      h("small", { class: "muted" }, `${g.progress.done}/${g.progress.total} steps · `, pill(g.needs.length && g.status === "active" ? "needs_you" : g.status))))));
  const g = goals.find(x => x.id === AP.goal);
  return h("div", {}, h("div", { class: "ap-bar" }, h("span", { class: "muted", text: `${goals.filter(x => ["active", "waiting", "planning", "needs_you", "paused"].includes(x.status)).length} open` }), h("span", { class: "spacer" }), add),
    h("div", { class: "br-grid" }, list, h("div", { class: "br-detail" }, apGoalDetail(g))));
}

function apGoalDetail(g) {
  const act = (label, ic, action, primary, confirmText) => h("button", { class: "btn small " + (primary ? "primary" : "ghost"), onclick: async () => {
    if (confirmText && !confirm(confirmText)) return;
    if (await apPost(`/api/goals/${g.id}/${action}`, {})) { T.sig["ap-goals"] = ""; renderAutopilot(); } } }, icon(ic, "sm"), label);
  const open = ["planning", "active", "waiting", "needs_you", "paused"].includes(g.status);
  const ctl = h("div", { class: "br-controls" },
    open && g.status !== "paused" ? act("Pause", "pause", "pause") : null,
    g.status === "paused" || g.status === "needs_you" ? act("Resume", "play", "resume", true) : null,
    open ? act("Re-plan", "sparkles", "replan", false, "Plan the steps that haven't started again?") : null,
    open ? h("button", { class: "btn small ghost", onclick: () => apBudget(g) }, icon("wallet", "sm"), "Budget") : null,
    open ? act("Cancel", "x", "cancel", false, "Cancel this goal? Finished steps and reports are kept.") : null,
    !open ? h("button", { class: "btn small ghost", onclick: async () => { if (!confirm("Delete this goal?")) return;
      const r = await api(`/api/goals/${g.id}`, { method: "DELETE" }); if (!r.error) { AP.goal = null; T.sig["ap-goals"] = ""; renderAutopilot(); } } }, icon("trash", "sm"), "Delete") : null);
  const b = g.budget || {}, u = g.used || {};
  const facts = h("div", { class: "br-stats" },
    grStat(`${g.progress.done}/${g.progress.total}`, "steps done"), grStat(`${u.runs || 0}/${b.max_runs || "∞"}`, "runs used"),
    grStat(b.max_cost ? `$${(g.spent || 0).toFixed(2)} / $${b.max_cost}` : `$${(g.spent || 0).toFixed(2)}`, "model spend"),
    grStat(g.team ? agentTeamName(g.team) : "Your team", g.temp_team ? "goal team" : "who works on it"));
  const blocked = g.blocked ? h("div", { class: "ap-note warn" }, icon("alert", "sm"), h("span", { text: g.blocked })) : null;
  const needs = g.needs.length ? h("div", { class: "ap-note" }, icon("inbox", "sm"),
    h("span", { text: `${g.needs.length} item${g.needs.length === 1 ? "" : "s"} from this goal ${g.needs.some(n => n.status === "pending") ? "waiting in Approvals" : "being reviewed by a teammate"}.` }),
    h("button", { class: "btn small", onclick: () => showView("approvals") }, "Open Approvals")) : null;
  const steps = h("ol", { class: "ap-steps" }, ...g.steps.map(s => {
    const res = s.result ? h("details", { class: "ap-res" }, h("summary", { text: s.status === "waiting" ? "Details" : "Result" }), (() => { const m = h("div", { class: "md" }); renderMd(m, s.result); return m; })()) : null;
    const isNext = g.next && g.next.n === s.n && open;
    return h("li", { class: "ap-step st-" + s.status + (isNext ? " next" : "") },
      h("span", { class: "ap-step-ic" }, icon(STEP_IC[s.status] || "clock", "sm")),
      h("div", { class: "ap-step-main" },
        h("div", { class: "ap-step-head" }, h("b", { text: s.text }), h("span", { class: "spacer" }),
          s.agent ? h("span", { class: "muted small", text: agentName(s.agent) }) : null,
          s.reviewer && ["review", "done"].includes(s.status) ? h("span", { class: "muted small", text: " · checked by " + agentName(s.reviewer) }) : null,
          h("span", { class: "pilltag muted-pill", text: s.status }),
          isNext ? h("button", { class: "btn tiny ghost", title: "Skip this step", onclick: async () => {
            if (await apPost(`/api/goals/${g.id}/skip`, { step: s.n })) { T.sig["ap-goals"] = ""; renderAutopilot(); } } }, "Skip") : null),
        s.feedback && s.status !== "done" ? h("div", { class: "muted small", text: "Reviewer: " + s.feedback.slice(0, 300) }) : null,
        res));
  }));
  const log = h("details", { class: "ap-log" }, h("summary", { text: "Activity" }),
    h("ul", {}, ...(g.log || []).slice(-25).reverse().map(e => h("li", {}, h("span", { class: "muted", text: ago(e.ts) + " · " }), e.text))));
  return h("div", { class: "ap-goal" },
    h("div", { class: "br-detail-head" }, h("div", {}, h("h2", { class: "ap-title", text: g.title }), pill(g.status),
      g.review ? h("span", { class: "pilltag muted-pill", title: "Another teammate checks each step", text: "Reviewed" }) : null), ctl),
    h("p", { class: "ap-text", text: g.text }), blocked, needs, facts,
    g.status === "planning" ? h("p", { class: "muted" }, h("span", { class: "spin" }), " Planning the steps…") : steps,
    g.summary && g.status === "done" ? h("div", { class: "ap-summary" }, h("b", { text: "Outcome" }), (() => { const m = h("div", { class: "md" }); renderMd(m, g.summary); return m; })()) : null,
    log);
}
function agentTeamName(id) { return (T.teams || []).find(t => t.id === id)?.name || id; }

function apNewGoal() {
  modal((box, close) => {
    const text = h("textarea", { class: "input", rows: 4, placeholder: "e.g. Find 20 design agencies in Berlin that fit us, research each, and draft a first email to the best 5" });
    const [team, teamL] = apCheck("Form a team just for this goal", "Argus designs teammates for it and retires them when it's done");
    const [review, reviewL] = apCheck("Review each step", "Another teammate checks every step before it counts; drafts reach Approvals only after that");
    review.checked = true;
    const runs = h("input", { class: "input", type: "number", min: 1, value: 30 });
    const hours = h("input", { class: "input", type: "number", min: 1, value: 72 });
    const cost = h("input", { class: "input", type: "number", min: 0, step: "0.5", value: 0 });
    const go = h("button", { class: "btn primary", onclick: async () => {
      go.disabled = true; go.textContent = "Starting…";
      const r = await apPost("/api/goals", { text: text.value, form_team: team.checked, review: review.checked,
        budget: { max_runs: +runs.value || 30, max_hours: +hours.value || 72, max_cost: +cost.value || 0 } }, "Goal started: the team plans it now");
      if (!r) { go.disabled = false; go.textContent = "Start goal"; return; }
      close(); AP.goal = r.id; T.sig["ap-goals"] = ""; renderAutopilot();
    } }, "Start goal");
    box.append(h("h2", { text: "New goal" }),
      h("p", { class: "sub", text: "Argus breaks it into steps, gives each to the right teammate, and keeps going for days, through restarts and usage limits. Anything it wants to send still waits for you in Approvals." }),
      apField("What should be achieved?", text), teamL, reviewL,
      h("div", { class: "ap-row3" }, apField("Max runs", runs), apField("Max hours", hours), apField("Max model spend ($, 0 = none)", cost)),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), go));
    text.focus();
  });
}

function apBudget(g) {
  modal((box, close) => {
    const b = g.budget || {};
    const runs = h("input", { class: "input", type: "number", min: 1, value: b.max_runs });
    const hours = h("input", { class: "input", type: "number", min: 1, value: b.max_hours });
    const cost = h("input", { class: "input", type: "number", min: 0, step: "0.5", value: b.max_cost || 0 });
    box.append(h("h2", { text: "Budget" }), h("p", { class: "sub", text: "When a goal reaches a limit it pauses and waits for you." }),
      h("div", { class: "ap-row3" }, apField("Max runs", runs), apField("Max hours", hours), apField("Max model spend ($)", cost)),
      h("div", { class: "modal-actions" }, h("button", { class: "btn primary", onclick: async () => {
        if (await apPost(`/api/goals/${g.id}/budget`, { budget: { max_runs: +runs.value, max_hours: +hours.value, max_cost: +cost.value } }, "Budget saved")) {
          close(); T.sig["ap-goals"] = ""; renderAutopilot(); } } }, "Save")));
  });
}

// ---------------------------------------------------------------- watches
async function apWatches(soft) {
  const d = await api("/api/watches");
  if (unchanged("ap-watches", d, soft)) return null;
  const input = h("input", { class: "input", placeholder: "Watch for… e.g. \"when https://rival.com/pricing changes\", \"new RFPs for data platforms\", \"when priya@acme.com emails\"" });
  const add = h("button", { class: "btn primary", onclick: async () => {
    if (!input.value.trim()) return input.focus();
    add.disabled = true;
    const r = await apPost("/api/watches", { text: input.value }, "Watch set");
    add.disabled = false;
    if (r) { T.sig["ap-watches"] = ""; renderAutopilot(); }
  } }, icon("plus", "sm"), "Add watch");
  input.onkeydown = (e) => { if (e.key === "Enter") add.click(); };
  const KIND = { page: ["globe", "Page"], news: ["news", "News"], search: ["search", "Web search"], inbox: ["mail", "Inbox"], graph: ["share", "Your graph"] };
  const watches = (d.watches || []).map(w => h("div", { class: "ap-watch" + (w.enabled ? "" : " off") },
    h("span", { class: "gr-ic" }, icon(KIND[w.kind]?.[0] || "radar", "sm")),
    h("div", { class: "ap-watch-main" }, h("b", { text: w.title }),
      h("small", { class: "muted", text: `${KIND[w.kind]?.[1] || w.kind}: ${w.target} · every ${apEvery(w.every)} · ${w.last ? "checked " + ago(w.last) : "not checked yet"} · ${w.alerts} alert${w.alerts === 1 ? "" : "s"}` }),
      w.error ? h("small", { class: "ap-err", text: w.error }) : null),
    switchEl(w.enabled, async (on) => { await api(`/api/watches/${w.id}`, { method: "PATCH", body: { enabled: on } }); T.sig["ap-watches"] = ""; }, "On/off"),
    h("button", { class: "btn tiny ghost", title: "Check now", onclick: async (e) => { e.currentTarget.disabled = true;
      const r = await apPost(`/api/watches/${w.id}/check`, {}); if (r) { toast(r.alerts.length ? `${r.alerts.filter(a => a.status === "new").length} alert(s), ${r.alerts.filter(a => a.status === "quiet").length} quiet` : (r.watch.error || "No change")); T.sig["ap-watches"] = ""; renderAutopilot(); } } }, icon("activity", "sm")),
    h("button", { class: "btn tiny ghost", title: "Remove", onclick: async () => { if (!confirm("Remove this watch?")) return;
      await api(`/api/watches/${w.id}`, { method: "DELETE" }); T.sig["ap-watches"] = ""; renderAutopilot(); } }, icon("trash", "sm"))));
  const alerts = (d.alerts || []).filter(a => AP.showQuiet ? a.status !== "dismissed" : ["new", "seen", "goal"].includes(a.status));
  const quiet = h("label", { class: "ap-check" }, (() => { const c = h("input", { type: "checkbox" }); c.checked = AP.showQuiet;
    c.onchange = () => { AP.showQuiet = c.checked; T.sig["ap-watches"] = ""; renderAutopilot(); }; return c; })(), h("span", { text: "Show low-scoring changes" }));
  const alertRow = (a) => h("div", { class: "ap-alert st-" + a.status },
    h("span", { class: "ap-score " + (a.score >= 70 ? "hi" : a.score >= 50 ? "mid" : "lo"), title: "How much it matters, 0-100", text: String(a.score) }),
    h("div", { class: "ap-alert-main" },
      h("b", {}, a.url ? h("a", { href: a.url, target: "_blank", rel: "noopener noreferrer", text: a.title }) : a.title),
      h("small", { class: "muted", text: `${a.watch_title} · ${ago(a.ts)}${a.why ? " · " + a.why : ""}` }),
      a.summary ? h("details", {}, h("summary", { text: "What changed" }), h("pre", { class: "ap-pre", text: a.summary })) : null),
    a.status === "goal" ? h("span", { class: "pilltag allow", text: "Goal started" }) : h("div", { class: "br-controls" },
      h("button", { class: "btn tiny", title: "Have the team act on it", onclick: async () => { const r = await apPost(`/api/alerts/${a.id}/goal`, {}, "Goal started");
        if (r) { AP.goal = r.goal; apOpen("goals", r.goal); } } }, icon("target", "sm"), "Act on it"),
      a.status !== "dismissed" ? h("button", { class: "btn tiny ghost", onclick: async () => { await apPost(`/api/alerts/${a.id}/dismissed`, {}); T.sig["ap-watches"] = ""; renderAutopilot(); } }, "Dismiss") : null));
  return h("div", {},
    h("div", { class: "ap-add" }, input, add),
    h("div", { class: "section-title row-title" }, h("span", { text: "Alerts" }), h("span", { class: "spacer" }), quiet),
    alerts.length ? h("div", { class: "ap-alerts" }, ...alerts.slice(0, 80).map(alertRow))
      : h("p", { class: "muted", text: "No alerts yet. A watch learns what's there on its first check, then tells you what changes and scores how much it matters to your goals, your graph and your company." }),
    h("div", { class: "section-title", text: `Watches (${(d.watches || []).length})` }),
    watches.length ? h("div", { class: "ap-watches" }, ...watches) : h("p", { class: "muted", text: "Nothing is being watched. Describe what to watch above, in a sentence." }));
}
function apEvery(m) { return m % 1440 === 0 ? `${m / 1440} day${m === 1440 ? "" : "s"}` : m % 60 === 0 ? `${m / 60} h` : `${m} min`; }

// ---------------------------------------------------------------- evidence
async function apEvidence(soft) {
  const d = await api("/api/evidence" + (AP.subject ? "?subject=" + encodeURIComponent(AP.subject) : ""));
  if (unchanged("ap-evidence", d, soft)) return null;
  const s = d.stats || {};
  const lookup = h("input", { class: "input", placeholder: "Show the evidence about… (a person, company or project)", value: AP.subject });
  lookup.onkeydown = (e) => { if (e.key === "Enter") { AP.subject = lookup.value.trim(); T.sig["ap-evidence"] = ""; renderAutopilot(); } };
  const check = h("textarea", { class: "input", rows: 3, placeholder: "Paste an answer, a draft or a report to check its claims against what's known" });
  const out = h("div", { class: "ap-check-out" });
  const checkBtn = h("button", { class: "btn", onclick: async () => {
    if (!check.value.trim()) return;
    checkBtn.disabled = true; out.replaceChildren(h("p", { class: "muted", text: "Checking…" }));
    const r = await apPost("/api/evidence/check", { text: check.value }); checkBtn.disabled = false;
    if (!r) return out.replaceChildren();
    out.replaceChildren(...(r.results.length ? r.results.map(x => h("div", { class: "ap-verdict v-" + x.verdict },
      h("span", { class: "pilltag " + ({ supported: "allow", contradicted: "deny" }[x.verdict] || "muted-pill"), text: x.verdict }),
      h("span", { text: ` ${x.subject} · ${x.attribute.replace(/_/g, " ")}: ${x.value}` }),
      ...(x.evidence || []).map(e => h("small", { class: "muted", text: ` · known: ${e.value} (${Math.round(e.confidence * 100)}%)` }))))
      : [h("p", { class: "muted", text: "No checkable claims found." })]));
  } }, icon("shield", "sm"), "Check claims");
  const groups = d.conflicts ? (d.conflicts.length ? d.conflicts.map(apConflict) : [h("p", { class: "muted", text: "No conflicts: no two sources disagree on anything Argus has recorded." })]) : null;
  const claims = d.claims ? (d.claims.length ? h("div", { class: "ap-claims" }, ...d.claims.map(c => apClaim(c, true)))
    : h("p", { class: "muted", text: `No recorded claims about "${AP.subject}".` })) : null;
  return h("div", {},
    h("div", { class: "br-stats" }, grStat(s.claims || 0, "claims"), grStat(s.conflicts || 0, "conflicts"), grStat(s.confirmed || 0, "checked by you")),
    h("div", { class: "ap-add" }, lookup, AP.subject ? h("button", { class: "btn ghost", onclick: () => { AP.subject = ""; T.sig["ap-evidence"] = ""; renderAutopilot(); } }, "Show conflicts") : null),
    claims || h("div", {}, h("div", { class: "section-title", text: "Where sources disagree" }), ...groups),
    h("div", { class: "section-title", text: "Check a text" }), check, h("div", { class: "ap-bar" }, checkBtn), out,
    h("p", { class: "muted small", text: "Claims come from team reports (read in the background), facts agents record, and what you add. Confidence weighs who said it, how strong the site is, and how many independent sources agree." }));
}
function apConflict(g) {
  return h("div", { class: "ap-conflict" }, h("div", { class: "ap-conflict-head" }, icon("alert", "sm"), h("b", { text: g.text })),
    ...g.claims.map(c => apClaim(c, false)));
}
function apClaim(c, showSubject) {
  const verdict = (v, label, primary) => h("button", { class: "btn tiny " + (primary ? "" : "ghost"), onclick: async () => {
    if (await apPost(`/api/evidence/claim/${c.id}`, { verdict: v }, "Saved")) { T.sig["ap-evidence"] = ""; renderAutopilot(); if (T.view === "graph" && typeof GR !== "undefined" && GR.sel) grShow(GR.sel); } } }, label);
  return h("div", { class: "ap-claim st-" + c.status },
    h("div", { class: "ap-claim-head" },
      h("b", { text: (showSubject ? `${c.subject_name} · ` : "") + `${c.attribute.replace(/_/g, " ")}: ${c.value}` }),
      h("span", { class: "spacer" }),
      h("span", { class: "ap-conf", title: "Confidence" }, (() => { const i = h("i"); i.style.width = Math.round(c.confidence * 100) + "%"; return i; })()),
      h("small", { class: "muted", text: `${Math.round(c.confidence * 100)}%` }),
      c.status === "confirmed" ? h("span", { class: "pilltag allow", text: "You checked" }) : c.status === "rejected" ? h("span", { class: "pilltag deny", text: "Wrong" }) : null,
      c.status !== "confirmed" ? verdict("confirmed", "Right", true) : null, c.status !== "rejected" ? verdict("rejected", "Wrong") : verdict("open", "Reopen")),
    h("div", { class: "ap-srcs" }, ...(c.sources || []).slice(-5).map(s => h("small", { class: "muted" },
      `${(typeof GR_SRC !== "undefined" && GR_SRC[s.kind]) || s.kind}${s.untrusted ? " (untrusted)" : ""} · `,
      /^https?:/.test(s.ref || "") ? h("a", { href: s.ref, target: "_blank", rel: "noopener noreferrer", text: domain(s.ref) }) : (s.label || s.ref || ""),
      s.quote ? ` · “${s.quote.slice(0, 120)}”` : ""))));
}

// ---------------------------------------------------------------- skill factory
async function apFactory(soft) {
  const d = await api("/api/factory");
  if (unchanged("ap-factory", d, soft)) return null;
  const what = h("textarea", { class: "input", rows: 3, placeholder: "Describe a job you want done the same way every time, e.g. \"turn a supplier invoice PDF into a row for our expenses sheet: date, vendor, net, VAT, total\"" });
  const ex = h("textarea", { class: "input", rows: 2, placeholder: "Optional examples to test it with (inputs and the results you want)" });
  const go = h("button", { class: "btn primary", onclick: async () => {
    if (what.value.trim().length < 15) return toast("Describe the job in a sentence or two", true);
    go.disabled = true; go.textContent = "Writing and testing…";
    const r = await apPost("/api/factory", { text: what.value, examples: ex.value }, "Draft ready");
    go.disabled = false; go.textContent = "Draft skill";
    if (r) { T.sig["ap-factory"] = ""; renderAutopilot(); apDraft(r); }
  } }, icon("sparkles", "sm"), "Draft skill");
  const sugg = (d.suggestions || []).map(s => h("div", { class: "ap-watch" }, h("span", { class: "gr-ic" }, icon("bulb", "sm")),
    h("div", { class: "ap-watch-main" }, h("b", { text: s.text }), h("small", { class: "muted", text: `You've asked ${agentName(s.agent)} for this ${s.times} times` })),
    h("button", { class: "btn tiny", onclick: async (e) => { e.currentTarget.disabled = true; const r = await apPost("/api/factory", { run: s.run_id }, "Draft ready");
      if (r) { T.sig["ap-factory"] = ""; renderAutopilot(); apDraft(r); } } }, "Make it a skill")));
  const ST = { draft: ["Draft", "muted-pill"], waiting: ["In Approvals", "ask"], installed: ["Installed", "allow"], rejected: ["Rejected", "deny"] };
  const TS = { passed: ["Test passed", "allow"], failed: ["Test failed", "deny"], not_run: ["Not tested (no sandbox)", "ask"], none: ["No code to test", "muted-pill"] };
  const drafts = (d.drafts || []).map(x => { const v = x.versions[x.versions.length - 1]; return h("button", { class: "ap-watch ap-click", onclick: () => apDraft(x) },
    h("span", { class: "gr-ic" }, icon("sparkles", "sm")),
    h("div", { class: "ap-watch-main" }, h("b", { text: x.name }), h("small", { class: "muted", text: `${x.description.slice(0, 140)} · v${v.v} · ${ago(x.updated)}` })),
    v.test ? pill(v.test.status, TS) : null, pill(x.status, ST)); });
  return h("div", {},
    h("div", { class: "section-title", text: "New skill" }), what, ex, h("div", { class: "ap-bar" },
      h("span", { class: "muted small", text: "Argus writes a SKILL.md (plus a helper and a test when there's logic), runs the test in the offline sandbox, and nothing is installed until you approve it." }),
      h("span", { class: "spacer" }), go),
    sugg.length ? h("div", {}, h("div", { class: "section-title", text: "Jobs you repeat" }), ...sugg) : null,
    h("div", { class: "section-title", text: "Drafts" }),
    drafts.length ? h("div", { class: "ap-watches" }, ...drafts) : h("p", { class: "muted", text: "No drafts yet. You can also save a finished run (Board → a report → Save as skill) or a browser recording (Browser → Recording → Save as skill)." }));
}

function apDraft(x) {
  modal((box, close) => {
    box.classList.add("wide");
    const v = x.versions[x.versions.length - 1];
    const files = Object.keys(v.files);
    let cur = "SKILL.md";
    const ta = h("textarea", { class: "input ap-code", rows: 16 });
    const tabs = h("div", { class: "seg" });
    const draw = () => { ta.value = v.files[cur] || ""; tabs.replaceChildren(...files.map(f => h("button", { class: f === cur ? "on" : "", onclick: () => { cur = f; draw(); } }, f))); };
    draw();
    const t = v.test || {};
    const refresh = (r) => { close(); T.sig["ap-factory"] = ""; renderAutopilot(); if (r && r.versions) apDraft(r); };
    box.append(h("h2", { text: x.name }), h("p", { class: "sub", text: `${x.description} · version ${v.v} of ${x.versions.length} · ${v.reason}` }),
      t.status ? h("div", { class: "ap-note" + (t.status === "failed" ? " warn" : "") }, icon(t.status === "passed" ? "check" : "alert", "sm"),
        h("span", { text: { passed: "The test passed in the sandbox.", failed: "The test failed.", not_run: "Not tested: no sandbox is available here.", none: "Nothing to test: this skill is a procedure." }[t.status] || t.status }),
        t.output && t.status !== "none" ? h("details", {}, h("summary", { text: "Output" }), h("pre", { class: "ap-pre", text: t.output })) : null) : null,
      tabs, ta,
      h("div", { class: "modal-actions" },
        h("button", { class: "btn ghost", onclick: async () => { if (!confirm("Delete this draft?")) return; await api(`/api/factory/${x.id}`, { method: "DELETE" }); refresh(); } }, icon("trash", "sm"), "Delete"),
        x.status === "installed" ? h("button", { class: "btn ghost", onclick: async () => { const fb = prompt("What should be better?"); if (!fb) return;
          toast("Writing an improved version…"); const r = await apPost("/api/factory", { improve: x.name, feedback: fb }, "New version ready"); if (r) refresh(r); } }, icon("sparkles", "sm"), "Improve") : null,
        h("button", { class: "btn ghost", onclick: async () => { const r = await apPost(`/api/factory/${x.id}/edit`, { path: cur, text: ta.value }, "Saved as a new version and tested"); if (r) refresh(r); } }, icon("edit", "sm"), "Save edit"),
        h("button", { class: "btn ghost", onclick: async () => { const r = await apPost(`/api/factory/${x.id}/test`, {}, "Tested"); if (r) refresh(r); } }, icon("play", "sm"), "Run test"),
        x.status !== "installed" && x.status !== "waiting" ? h("button", { class: "btn primary", onclick: async () => { const r = await apPost(`/api/factory/${x.id}/submit`, {}, "Sent to Approvals"); if (r) refresh(); } }, icon("send", "sm"), "Send for approval") : null));
  });
}

// ---------------------------------------------------------------- models (router)
async function apModels(soft) {
  const d = await api("/api/router");
  if (unchanged("ap-models", d, soft)) return null;
  const st = d.settings, t = d.tiers;
  const sel = (key, label, hint) => {
    const s = h("select", { class: "input" }, h("option", { value: "", text: `Automatic (${t[key] || "none"})` }),
      ...d.available.map(m => h("option", { value: m, text: m })));
    s.value = st[key] || "";
    s.onchange = async () => { const r = await api("/api/router", { method: "PATCH", body: { [key]: s.value } }); if (r.error) toast(r.error, true); else { toast("Saved"); T.sig["ap-models"] = ""; renderAutopilot(); } };
    return apField(label, s, hint);
  };
  const priv = h("select", { class: "input" }, ...[["prefer_local", "Prefer a model on this computer"], ["local_only", "Only models on this computer"], ["any", "Any model"]].map(([v, l]) => h("option", { value: v, text: l })));
  priv.value = st.private;
  priv.onchange = async () => { await api("/api/router", { method: "PATCH", body: { private: priv.value } }); toast("Saved"); };
  const u = d.usage;
  const row = (m) => h("tr", {}, h("td", {}, m.model, m.local ? h("span", { class: "pilltag muted-pill", text: " local" }) : null, d.usage.failing[m.model] ? h("span", { class: "pilltag deny", title: d.usage.failing[m.model].error, text: " resting" }) : null),
    h("td", { text: String(m.n) }), h("td", { text: m.fail ? String(m.fail) : "–" }), h("td", { text: m.avg_ms ? (m.avg_ms / 1000).toFixed(1) + " s" : "–" }),
    h("td", { text: m.in || m.out ? `${apK(m.in)} / ${apK(m.out)}` : "–" }), h("td", { text: m.cost ? "$" + m.cost.toFixed(3) : (m.local ? "free" : "–") }));
  return h("div", {},
    h("p", { class: "muted", text: "Each step goes to the right model: a cheap one for reading and extraction, a strong one for planning, writing and agent runs, and one on this computer for your private chats and notes. If a model errors or hits its limit, the next one takes over." }),
    h("div", { class: "ap-row3" }, sel("cheap", "Cheap: reading, extraction, scoring"), sel("strong", "Strong: planning, writing, reviewing"), sel("local", "Local: private text")),
    apField("Private text (your chats, notes, memories)", priv),
    h("div", { class: "section-title", text: `Last ${u.days} days` }),
    h("div", { class: "br-stats" }, grStat(u.total.n, "model calls"), grStat(u.total.fail, "failures"), grStat(`${apK(u.total.in)} / ${apK(u.total.out)}`, "tokens in / out"), grStat("$" + u.total.cost.toFixed(2), "API spend")),
    u.models.length ? h("table", { class: "ap-table" }, h("thead", {}, h("tr", {}, ...["Model", "Calls", "Failed", "Avg time", "Tokens in / out", "Cost"].map(x => h("th", { text: x })))),
      h("tbody", {}, ...u.models.map(row))) : h("p", { class: "muted", text: "No model calls recorded yet." }),
    u.kinds.length ? h("p", { class: "muted small", text: "By kind: " + u.kinds.map(k => `${k.kind} ${k.n}`).join(" · ") }) : null,
    h("p", { class: "muted small", text: "Subscription brains (Claude, ChatGPT) show calls and time but no cost; API spend comes from the providers' prices." }));
}
function apK(n) { return n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? (n / 1e3).toFixed(1) + "k" : String(n || 0); }

window.renderAutopilot = renderAutopilot;
