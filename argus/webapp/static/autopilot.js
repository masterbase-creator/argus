"use strict";
/* Argus Autopilot page: the work Argus does on its own.
   Today (the daily briefing with meeting prep), Goals (long-running, step by step, with budgets, review and goal teams), Watches (what Argus keeps an eye on, and
   its alerts), Evidence (claims, confidence and conflicts), Skill factory (drafted skills, tested and approved by
   you), Models (which model does which kind of step, and what it costs), Memory (search everything by meaning),
   Learning (lessons from your approvals, edits and rejections) and Apps (native desktop app control).
   Uses helpers from app.js (h, icon, api, toast, modal, renderMd, $) and team.js (T, pageHead, agentName, ago, unchanged). */

const AP = { tab: store.get("apTab", "today"), goal: null, showQuiet: false, subject: "", recallQ: "", brief: null };
const AP_TABS = [["today", "Today", "sun"], ["goals", "Goals", "target"], ["watches", "Watches", "radar"],
  ["evidence", "Evidence", "shield"], ["memory", "Memory", "search"], ["learning", "Learning", "brain"],
  ["factory", "Skill factory", "sparkles"], ["models", "Models", "cpu"], ["apps", "Apps", "monitor"]];
const GOAL_ST = { planning: ["Planning", "running"], active: ["Working", "running"], waiting: ["Waiting", "ask"],
  needs_you: ["Needs you", "ask"], paused: ["Paused", "muted-pill"], done: ["Done", "allow"], failed: ["Failed", "deny"],
  cancelled: ["Cancelled", "muted-pill"] };
const STEP_IC = { todo: "clock", queued: "clock", running: "activity", review: "users", waiting: "bell", done: "check",
  failed: "alert", skipped: "x" };

function apOpen(tab, goal) {
  if (goal) AP.goal = goal;
  const onBoard = { goals: "goals", recipes: "recipes", today: "today", watches: "alerts" }[tab];
  if (onBoard && window.boardTab) return boardTab(onBoard);
  if (window.settingsOpen && { evidence: 1, memory: 1, learning: 1, factory: 1, models: 1, apps: 1 }[tab]) return settingsOpen(tab);
  AP.tab = tab; store.set("apTab", tab); showView("autopilot");
}
window.apOpen = apOpen;

// The panels below also live inside other pages (the Board's Goals/Today/Alerts tabs, the Settings sections):
// AP.host is the page that shows them now, so a panel refreshes its own page.
function apRerender() { (AP.host || renderAutopilot)(); }
window.apRerender = apRerender;

async function renderAutopilot(soft) {
  AP.host = null;
  const page = $("page");
  const tabs = h("div", { class: "seg" }, ...AP_TABS.map(([k, l, ic]) => h("button", { class: AP.tab === k ? "on" : "",
    onclick: () => { AP.tab = k; store.set("apTab", k); apRerender(); } }, icon(ic, "sm"), " " + l)));
  const fn = { today: apToday, goals: apGoals, watches: apWatches, evidence: apEvidence, factory: apFactory, models: apModels,
    memory: apMemory, learning: apLearning, apps: apApps }[AP.tab] || apToday;
  const body = await fn(soft);
  if (body === null || T.view !== "autopilot") return;  // unchanged, or you moved on
  page.replaceChildren(h("div", { class: "page-inner" },
    pageHead("Autopilot", "What Argus works on by itself: your day, goals over days, watches, evidence, what it learns from you, new skills and the models behind them.", tabs),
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
    onclick: () => { AP.goal = g.id; T.sig["ap-goals"] = ""; apRerender(); } },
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
    if (await apPost(`/api/goals/${g.id}/${action}`, {})) { T.sig["ap-goals"] = ""; apRerender(); } } }, icon(ic, "sm"), label);
  const open = ["planning", "active", "waiting", "needs_you", "paused"].includes(g.status);
  const ctl = h("div", { class: "br-controls" },
    open && g.status !== "paused" ? act("Pause", "pause", "pause") : null,
    g.status === "paused" || g.status === "needs_you" ? act("Resume", "play", "resume", true) : null,
    open ? act("Re-plan", "sparkles", "replan", false, "Plan the steps that haven't started again?") : null,
    open ? h("button", { class: "btn small ghost", onclick: () => apBudget(g) }, icon("wallet", "sm"), "Budget") : null,
    open ? h("button", { class: "btn small ghost", onclick: () => apDeadline(g) }, icon("calendar", "sm"), "Deadline") : null,
    g.deadline ? h("a", { class: "btn small ghost", href: `/api/goals/${g.id}/deadline.ics`, download: "", title: "Add the deadline to your calendar" }, icon("calendar", "sm"), ".ics") : null,
    open ? act("Cancel", "x", "cancel", false, "Cancel this goal? Finished steps and reports are kept.") : null,
    !open ? h("button", { class: "btn small ghost", onclick: async () => { if (!confirm("Delete this goal?")) return;
      const r = await api(`/api/goals/${g.id}`, { method: "DELETE" }); if (!r.error) { AP.goal = null; T.sig["ap-goals"] = ""; apRerender(); } } }, icon("trash", "sm"), "Delete") : null);
  const b = g.budget || {}, u = g.used || {};
  const facts = h("div", { class: "br-stats" },
    grStat(`${g.progress.done}/${g.progress.total}`, "steps done"), grStat(`${u.runs || 0}/${b.max_runs || "∞"}`, "runs used"),
    grStat(b.max_cost ? `$${(g.spent || 0).toFixed(2)} / $${b.max_cost}` : `$${(g.spent || 0).toFixed(2)}`, "model spend"),
    grStat(g.team ? agentTeamName(g.team) : "Your team", g.temp_team ? "goal team" : "who works on it"),
    g.deadline ? grStat(g.deadline, "deadline") : null);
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
            if (await apPost(`/api/goals/${g.id}/skip`, { step: s.n })) { T.sig["ap-goals"] = ""; apRerender(); } } }, "Skip") : null),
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
    const deadline = h("input", { class: "input", type: "date" });
    const go = h("button", { class: "btn primary", onclick: async () => {
      go.disabled = true; go.textContent = "Starting…";
      const r = await apPost("/api/goals", { text: text.value, form_team: team.checked, review: review.checked, deadline: deadline.value || null,
        budget: { max_runs: +runs.value || 30, max_hours: +hours.value || 72, max_cost: +cost.value || 0 } }, "Goal started: the team plans it now");
      if (!r) { go.disabled = false; go.textContent = "Start goal"; return; }
      close(); AP.goal = r.id; T.sig["ap-goals"] = ""; apRerender();
    } }, "Start goal");
    box.append(h("h2", { text: "New goal" }),
      h("p", { class: "sub", text: "Argus breaks it into steps, gives each to the right teammate, and keeps going for days, through restarts and usage limits. Anything it wants to send still waits for you in Approvals." }),
      apField("What should be achieved?", text), teamL, reviewL,
      apField("Deadline (optional)", deadline, "Shown in your daily briefing, with a warning when it's at risk"),
      h("div", { class: "ap-row3" }, apField("Max runs", runs), apField("Max hours", hours), apField("Max model spend ($, 0 = none)", cost)),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), go));
    text.focus();
  });
}

function apDeadline(g) {
  modal((box, close) => {
    const d = h("input", { class: "input", type: "date", value: g.deadline || "" });
    const save = async (v) => { const r = await apPost(`/api/goals/${g.id}/deadline`, { deadline: v }, v ? "Deadline set" : "Deadline removed"); if (r) { close(); T.sig["ap-goals"] = ""; apRerender(); } };
    box.append(h("h2", { text: "Deadline" }), apField("Due on", d),
      h("div", { class: "modal-actions" }, g.deadline ? h("button", { class: "btn ghost", onclick: () => save(null) }, "Remove") : null,
        h("button", { class: "btn ghost", onclick: close }, "Cancel"), h("button", { class: "btn primary", onclick: () => save(d.value || null) }, "Save")));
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
          close(); T.sig["ap-goals"] = ""; apRerender(); } } }, "Save")));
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
    if (r) { T.sig["ap-watches"] = ""; apRerender(); }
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
      const r = await apPost(`/api/watches/${w.id}/check`, {}); if (r) { toast(r.alerts.length ? `${r.alerts.filter(a => a.status === "new").length} alert(s), ${r.alerts.filter(a => a.status === "quiet").length} quiet` : (r.watch.error || "No change")); T.sig["ap-watches"] = ""; apRerender(); } } }, icon("activity", "sm")),
    h("button", { class: "btn tiny ghost", title: "Remove", onclick: async () => { if (!confirm("Remove this watch?")) return;
      await api(`/api/watches/${w.id}`, { method: "DELETE" }); T.sig["ap-watches"] = ""; apRerender(); } }, icon("trash", "sm"))));
  const alerts = (d.alerts || []).filter(a => AP.showQuiet ? a.status !== "dismissed" : ["new", "seen", "goal"].includes(a.status));
  const quiet = h("label", { class: "ap-check" }, (() => { const c = h("input", { type: "checkbox" }); c.checked = AP.showQuiet;
    c.onchange = () => { AP.showQuiet = c.checked; T.sig["ap-watches"] = ""; apRerender(); }; return c; })(), h("span", { text: "Show low-scoring changes" }));
  const alertRow = (a) => h("div", { class: "ap-alert st-" + a.status },
    h("span", { class: "ap-score " + (a.score >= 70 ? "hi" : a.score >= 50 ? "mid" : "lo"), title: "How much it matters, 0-100", text: String(a.score) }),
    h("div", { class: "ap-alert-main" },
      h("b", {}, a.url ? h("a", { href: a.url, target: "_blank", rel: "noopener noreferrer", text: a.title }) : a.title),
      h("small", { class: "muted", text: `${a.watch_title} · ${ago(a.ts)}${a.why ? " · " + a.why : ""}` }),
      a.summary ? h("details", {}, h("summary", { text: "What changed" }), h("pre", { class: "ap-pre", text: a.summary })) : null),
    a.status === "goal" ? h("span", { class: "pilltag allow", text: "Goal started" }) : h("div", { class: "br-controls" },
      h("button", { class: "btn tiny", title: "Have the team act on it", onclick: async () => { const r = await apPost(`/api/alerts/${a.id}/goal`, {}, "Goal started");
        if (r) { AP.goal = r.goal; apOpen("goals", r.goal); } } }, icon("target", "sm"), "Act on it"),
      a.status !== "dismissed" ? h("button", { class: "btn tiny ghost", onclick: async () => { await apPost(`/api/alerts/${a.id}/dismissed`, {}); T.sig["ap-watches"] = ""; apRerender(); } }, "Dismiss") : null));
  return h("div", {},
    h("div", { class: "ap-add" }, input, add),
    h("div", { class: "section-title row-title" }, h("span", { text: "Alerts" }), h("span", { class: "spacer" }), quiet),
    alerts.length ? h("div", { class: "ap-alerts" }, ...alerts.slice(0, 80).map(alertRow))
      : h("p", { class: "muted", text: "No alerts yet. A watch learns what's there on its first check, then tells you what changes and scores how much it matters to your goals, your graph and your company." }),
    h("div", { class: "section-title", text: `Watches (${(d.watches || []).length})` }),
    watches.length ? h("div", { class: "ap-watches" }, ...watches) : h("p", { class: "muted", text: "Nothing is being watched. Describe what to watch above, in a sentence." }));
}
function apEvery(m) { return m % 1440 === 0 ? `${m / 1440} day${m === 1440 ? "" : "s"}` : m % 60 === 0 ? `${m / 60} h` : `${m} min`; }

// ---------------------------------------------------------------- recipes
const RECIPE_SCHEDULES = [["manual", "Only when I run it"], ["daily 08:00", "Every day at 08:00"], ["weekdays 09:00", "Weekdays at 09:00"],
  ["weekly mon 09:00", "Mondays at 09:00"], ["weekly fri 16:00", "Fridays at 16:00"], ["every 2h 08-20", "Every 2 hours, 08-20"]];
const RUN_ST = { ok: ["Done", "allow"], failed: ["Failed", "deny"], stopped: ["Stopped", "muted-pill"] };
function scheduleText(s) { const hit = RECIPE_SCHEDULES.find(([v]) => v === s); return hit ? hit[1] : s; }

async function apRecipes(soft) {
  const d = await api("/api/recipes");
  if (unchanged("ap-recipes", d, soft)) return null;
  AP.recipeMates = d.teammates || [];
  const mate = (id) => AP.recipeMates.find(a => a.id === id) || { id, title: id };
  const refresh = (r) => { if (r) { T.sig["ap-recipes"] = ""; apRerender(); } };
  const describe = h("input", { class: "input", placeholder: "Describe one… e.g. \"every Monday, pull last week's Stripe revenue, compare it with the week before and write me a summary\"" });
  const draft = h("button", { class: "btn primary", onclick: async () => {
    if (!describe.value.trim()) return recipeEditor();
    draft.disabled = true; draft.lastChild.textContent = "Planning…";
    const r = await apPost("/api/recipes/draft", { text: describe.value });
    draft.disabled = false; draft.lastChild.textContent = "Plan it";
    if (r) recipeEditor(r, describe.value);
  } }, icon("sparkles", "sm"), "Plan it");
  describe.onkeydown = (e) => { if (e.key === "Enter") draft.click(); };
  const card = (r) => {
    const a = r.active, last = (r.runs || [])[0];
    const chain = h("ol", { class: "rc-steps" }, ...r.steps.map((s, i) => h("li", { class: a && a.step === i ? "on" : a && a.step > i ? "done" : "" },
      agentIcon(mate(s.agent)), h("div", {}, h("b", { text: mate(s.agent).title }), h("small", { class: "muted", text: s.text })))));
    const when = a ? `Running: step ${a.step + 1} of ${r.steps.length} · started ${ago(a.started)}`
      : `${scheduleText(r.schedule)}` + (r.next ? ` · next ${new Date(r.next).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })}` : "")
        + (last ? ` · last run ${ago(last.finished)}` : " · never run");
    const history = (r.runs || []).slice(0, 5).map(x => h("details", { class: "rc-run" },
      h("summary", {}, pill(x.status, RUN_ST), h("span", { class: "muted small", text: " " + [new Date(x.finished).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }), x.reason === "schedule" ? "scheduled" : x.reason].filter(Boolean).join(" · ") }),
        x.tainted ? h("span", { class: "pilltag ask", title: "A step read content from outside (web, email or apps)", text: "outside content" }) : null,
        null),
      x.note ? h("p", { class: "ap-err", text: x.note }) : null,
      x.result ? (() => { const m = h("div", { class: "md rc-result" }); renderMd(m, x.result); return m; })() : null,
      h("ul", { class: "rc-run-steps" }, ...(x.steps || []).map(st => h("li", {}, h("b", { text: `${st.step}. ${mate(st.agent).title}` }), " ", pill(st.status, RUN_ST), h("small", { class: "muted", text: " " + (st.summary || "") }))))));
    return h("div", { class: "rc-card" + (r.enabled ? "" : " off") },
      h("div", { class: "rc-head" }, h("div", { class: "rc-title" }, h("b", { text: r.title }), h("small", { class: "muted", text: when })),
        switchEl(r.enabled, async (on) => { await api(`/api/recipes/${r.id}`, { method: "PATCH", body: { enabled: on } }); T.sig["ap-recipes"] = ""; }, "On or off")),
      chain,
      h("div", { class: "br-controls" },
        a ? h("button", { class: "btn tiny", onclick: async () => refresh(await apPost(`/api/recipes/${r.id}/stop`, {}, "Stopped")) }, icon("pause", "sm"), "Stop")
          : h("button", { class: "btn tiny primary", onclick: async () => refresh(await apPost(`/api/recipes/${r.id}/run`, {}, "Started: the steps show on the Work tab")) }, icon("play", "sm"), "Run now"),
        h("button", { class: "btn tiny ghost", onclick: () => recipeEditor(r) }, icon("edit", "sm"), "Edit"),
        h("button", { class: "btn tiny ghost", onclick: async () => { if (!confirm(`Delete the recipe "${r.title}"?`)) return;
          const x = await api(`/api/recipes/${r.id}`, { method: "DELETE" }); if (x.error) toast(x.error, true); refresh(true); } }, icon("trash", "sm"), "Delete")),
      r.page ? pageLinks(r.page, () => { T.sig["ap-recipes"] = ""; apRerender(); })
        : (r.runs || []).some(x => x.status === "ok") ? h("div", { class: "pg-links" }, h("small", { class: "muted", text: "Share the result: " }),
          h("button", { class: "btn small ghost", onclick: async () => refresh(await apPost(`/api/recipes/${r.id}/page`, {}, "Page made: it updates after every run")) }, icon("globe", "sm"), "Make a page")) : null,
      history.length ? h("div", { class: "rc-history" }, h("div", { class: "section-title", text: "Recent runs" }), ...history) : null);
  };
  const scheduled = (d.recipes || []).some(r => r.enabled && r.schedule !== "manual");
  return h("div", {},
    h("div", { class: "ap-add rc-add" }, describe, draft, h("button", { class: "btn", onclick: () => recipeEditor() }, icon("plus", "sm"), "Build by hand")),
    scheduled && !d.daemon ? h("p", { class: "ap-err small", text: "Scheduled recipes run while the team runs in the background (Team > Run in background). Run now always works." }) : null,
    (d.recipes || []).length ? h("div", { class: "rc-list" }, ...d.recipes.map(card))
      : apEmpty("layers", "No recipes yet", "Describe a routine in a sentence and Argus plans the steps, or build one by hand. Steps are done by your teammates; anything that goes out still waits for your approval."));
}

function recipeEditor(r = {}, described = "") {
  const mates = AP.recipeMates || [];
  modal((box, close) => {
    const title = h("input", { class: "input", value: r.title || "", placeholder: "Weekly revenue summary" });
    const sched = h("select", { class: "input" }, ...RECIPE_SCHEDULES.map(([v, l]) => h("option", { value: v, text: l })), h("option", { value: "custom", text: "Something else…" }));
    const custom = h("input", { class: "input mono", placeholder: "weekly wed 14:00, every 30m 08-20, or a cron line", hidden: true });
    const known = RECIPE_SCHEDULES.some(([v]) => v === (r.schedule || "manual"));
    sched.value = known ? (r.schedule || "manual") : "custom"; custom.value = known ? "" : r.schedule; custom.hidden = known;
    sched.onchange = () => { custom.hidden = sched.value !== "custom"; if (!custom.hidden) custom.focus(); };
    let steps = (r.steps || [{ agent: mates.find(a => a.id === "chief")?.id || mates[0]?.id, text: "" }]).map(s => ({ ...s }));
    const list = h("div", { class: "rc-edit-steps" });
    const draw = () => list.replaceChildren(...steps.map((s, i) => {
      const who = h("select", { class: "input", onchange: (e) => { s.agent = e.target.value; } }, ...mates.map(a => h("option", { value: a.id, text: a.title })));
      who.value = s.agent;
      const what = h("textarea", { class: "input", rows: 2, placeholder: i ? "What to do with the previous step's result" : "What to do first", oninput: (e) => { s.text = e.target.value; } });
      what.value = s.text || "";
      const btn = (ic, title, fn, off) => h("button", { class: "btn tiny ghost", title, disabled: !!off, onclick: () => { fn(); draw(); } }, ic === "up" ? "↑" : icon(ic, "sm"));
      return h("div", { class: "rc-edit-step" }, h("span", { class: "rc-n", text: String(i + 1) }),
        h("div", { class: "rc-edit-main" }, who, what),
        h("div", { class: "rc-edit-btns" }, btn("up", "Move up", () => { [steps[i - 1], steps[i]] = [steps[i], steps[i - 1]]; }, i === 0),
          btn("trash", "Remove step", () => steps.splice(i, 1), steps.length === 1)));
    }), steps.length < 8 ? h("button", { class: "btn small ghost", onclick: () => { steps.push({ agent: steps[steps.length - 1]?.agent || mates[0]?.id, text: "" }); draw(); } }, icon("plus", "sm"), "Add a step") : null);
    draw();
    const [email, emailRow] = apCheck("Email me the result", "To your own address (Connections > Email), like the morning digest");
    const [page, pageRow] = apCheck("Publish the result as a page I can share", "A private link anyone you give it to can open; you can turn it off");
    email.checked = !!r.deliver?.email; page.checked = !!r.deliver?.page;
    const save = async (runNow) => {
      const body = { title: title.value, schedule: sched.value === "custom" ? custom.value : sched.value, steps, deliver: { email: email.checked, page: page.checked } };
      const x = r.id ? await api(`/api/recipes/${r.id}`, { method: "PATCH", body }) : await api("/api/recipes", { method: "POST", body: { ...body, run_now: runNow } });
      if (x.error) return toast(x.error, true);
      if (r.id && runNow) await apPost(`/api/recipes/${r.id}/run`, {});
      toast(runNow ? "Saved and started" : "Saved"); close(); T.sig["ap-recipes"] = ""; apRerender();
    };
    box.append(h("h2", { text: r.id ? "Edit recipe" : "New recipe" }),
      described ? h("p", { class: "sub", text: (r.drafted ? "Argus planned this from: " : "Argus couldn't plan the steps (no model gave a usable answer), so here's a one-step start for: ") + `"${described}". Change anything before saving.` }) : h("p", { class: "sub", text: "Each step is a job for one teammate, who gets the previous step's result. Anything that goes out (email, posts, payments) still waits in Approvals." }),
      apField("Name", title), apField("When", sched), custom,
      h("div", { class: "section-title", text: "Steps" }), list,
      h("div", { class: "section-title", text: "When it's done" }), h("p", { class: "muted small", text: "You always get a notification, and the result is kept here and in the last teammate's chat." }), emailRow, pageRow,
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"),
        h("button", { class: "btn", onclick: () => save(false) }, "Save"), h("button", { class: "btn primary", onclick: () => save(true) }, icon("play", "sm"), "Save and run")));
    title.focus();
  });
}

// ---------------------------------------------------------------- evidence
async function apEvidence(soft) {
  const d = await api("/api/evidence" + (AP.subject ? "?subject=" + encodeURIComponent(AP.subject) : ""));
  if (unchanged("ap-evidence", d, soft)) return null;
  const s = d.stats || {};
  const lookup = h("input", { class: "input", placeholder: "Show the evidence about… (a person, company or project)", value: AP.subject });
  lookup.onkeydown = (e) => { if (e.key === "Enter") { AP.subject = lookup.value.trim(); T.sig["ap-evidence"] = ""; apRerender(); } };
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
    h("div", { class: "ap-add" }, lookup, AP.subject ? h("button", { class: "btn ghost", onclick: () => { AP.subject = ""; T.sig["ap-evidence"] = ""; apRerender(); } }, "Show conflicts") : null),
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
    if (await apPost(`/api/evidence/claim/${c.id}`, { verdict: v }, "Saved")) { T.sig["ap-evidence"] = ""; apRerender(); if (T.view === "graph" && typeof GR !== "undefined" && GR.sel) grShow(GR.sel); } } }, label);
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
    if (r) { T.sig["ap-factory"] = ""; apRerender(); apDraft(r); }
  } }, icon("sparkles", "sm"), "Draft skill");
  const sugg = (d.suggestions || []).map(s => h("div", { class: "ap-watch" }, h("span", { class: "gr-ic" }, icon("bulb", "sm")),
    h("div", { class: "ap-watch-main" }, h("b", { text: s.text }), h("small", { class: "muted", text: `You've asked ${agentName(s.agent)} for this ${s.times} times` })),
    h("button", { class: "btn tiny", onclick: async (e) => { e.currentTarget.disabled = true; const r = await apPost("/api/factory", { run: s.run_id }, "Draft ready");
      if (r) { T.sig["ap-factory"] = ""; apRerender(); apDraft(r); } } }, "Make it a skill")));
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
    const refresh = (r) => { close(); T.sig["ap-factory"] = ""; apRerender(); if (r && r.versions) apDraft(r); };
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
    s.onchange = async () => { const r = await api("/api/router", { method: "PATCH", body: { [key]: s.value } }); if (r.error) toast(r.error, true); else { toast("Saved"); T.sig["ap-models"] = ""; apRerender(); } };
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

// ---------------------------------------------------------------- today (briefing)
async function apToday(soft) {
  const d = await api("/api/briefing");
  if (unchanged("ap-today", d, soft)) return null;
  const st = d.settings;
  const b = AP.brief && d.history.some(x => x.date === AP.brief.date && x.kind === AP.brief.kind) && AP.brief.created >= (d.latest?.created || "") ? AP.brief : d.latest;
  const make = (kind) => h("button", { class: "btn " + (kind === "daily" ? "primary" : "ghost"), onclick: async (e) => {
    e.target.disabled = true; e.target.textContent = "Putting it together…";
    const r = await apPost("/api/briefing", { kind }); AP.brief = r?.latest || null; T.sig["ap-today"] = ""; apRerender(); } },
    icon(kind === "daily" ? "sun" : "calendar", "sm"), kind === "daily" ? "Brief me now" : "Weekly review");
  const time = h("input", { class: "input ap-time", type: "time", value: st.time });
  time.onchange = async () => { const r = await api("/api/briefing", { method: "PATCH", body: { time: time.value } }); toast(r.error || "Saved", !!r.error); };
  const day = h("select", { class: "input ap-time" }, h("option", { value: "", text: "no weekly review" }),
    ...["mon", "tue", "wed", "thu", "fri", "sat", "sun"].map(x => h("option", { value: x, text: "weekly on " + x })));
  day.value = st.weekly_day || "";
  day.onchange = async () => { await api("/api/briefing", { method: "PATCH", body: { weekly_day: day.value } }); toast("Saved"); };
  const on = switchEl(st.enabled, async (v) => { await api("/api/briefing", { method: "PATCH", body: { enabled: v } }); toast(v ? "Daily briefing on" : "Daily briefing off"); });
  const bar = h("div", { class: "ap-bar" }, on, h("span", { class: "muted", text: "Every day at" }), time, day, h("span", { class: "spacer" }), make("weekly"), make("daily"));
  const calNote = d.calendar ? null : h("div", { class: "ap-note" }, icon("calendar", "sm"),
    h("span", { text: "Connect your calendar (its private iCal link) to get your meetings and meeting prep here." }),
    h("button", { class: "btn small", onclick: () => { T.tab = "company"; showView("team"); } }, "Connections"));
  if (!b) return h("div", {}, bar, calNote, apEmpty("sun", "No briefing yet", "Every morning Argus puts your day together: meetings with prep from your graph, what needs you, goals and deadlines, hot alerts and what the team did.", make("daily")));
  const md = h("div", { class: "md ap-brief" }); renderMd(md, b.markdown);
  const hist = d.history.length > 1 ? h("select", { class: "input ap-time" }, ...d.history.map(x => h("option", { value: x.date + "|" + x.kind, text: `${x.date} ${x.kind}` }))) : null;
  if (hist) { hist.value = b.date + "|" + b.kind; hist.onchange = async () => { const [dt, k] = hist.value.split("|"); AP.brief = await api(`/api/briefing/${dt}/${k}`); T.sig["ap-today"] = ""; apRerender(); }; }
  const n = b.needs_you, due = b.goals.due.filter(g => g.at_risk);
  const prep = h("input", { class: "input", placeholder: "Prepare for a meeting: a name or title, e.g. Priya, Studio Nord" });
  const prepOut = h("div", {});
  prep.onkeydown = async (e) => { if (e.key !== "Enter" || !prep.value.trim()) return;
    prepOut.replaceChildren(h("p", { class: "muted" }, h("span", { class: "spin" }), " Looking through your graph…"));
    const r = await api("/api/briefing/prep?q=" + encodeURIComponent(prep.value)); prepOut.replaceChildren(apPrep(r)); };
  return h("div", {}, bar, calNote,
    b.summary ? h("div", { class: "ap-summary" }, h("b", { text: "In short" }), h("p", { text: b.summary })) : null,
    h("div", { class: "br-stats" },
      grStat(b.calendar.connected ? b.calendar.meetings.length : "–", "meetings today"),
      grStat(b.calendar.free_hours ?? "–", "free hours"),
      grStat(n.approvals, "waiting for you"), grStat(due.length, "goals at risk"), grStat(b.alerts.length, "hot alerts")),
    h("div", { class: "ap-bar" }, h("span", { class: "muted small", text: `Made ${ago(b.created)}` }), h("span", { class: "spacer" }), hist,
      n.approvals ? h("button", { class: "btn small", onclick: () => showView("approvals") }, icon("inbox", "sm"), "Open Approvals") : null),
    md,
    b.calendar.meetings.some(m => m.people.length) ? h("div", { class: "section-title", text: "Meeting prep" }) : null,
    ...b.calendar.meetings.filter(m => m.people.length).map(apPrep),
    h("div", { class: "section-title", text: "Prepare for any meeting" }), prep, prepOut);
}
function apPrep(m) {
  if (!m || m.error) return h("p", { class: "muted", text: m?.error || "Nothing found." });
  const e = m.event || {};
  return h("div", { class: "ap-prep" },
    h("b", { text: `${e.time ? e.time + " · " : ""}${e.title}` }),
    m.people.length ? null : h("p", { class: "muted small", text: "Nothing about this in your graph, CRM or goals yet." }),
    ...m.people.map(p => h("div", { class: "ap-prep-p" },
      h("button", { class: "linkish", onclick: () => window.grOpen ? grOpen(p.id) : showView("graph") }, h("b", { text: p.name }), h("span", { class: "muted", text: ` · ${p.type}` })),
      p.relations.length ? h("div", { class: "small", text: p.relations.join(" · ") }) : null,
      p.facts.length ? h("div", { class: "small muted", text: p.facts.join(" · ") }) : null,
      ...p.reports.map(r => h("div", { class: "small muted", text: `${r.date} ${agentName(r.agent)}: ${r.excerpt}` })))),
    ...m.leads.map(l => h("div", { class: "small", text: `CRM: ${l.name} is ${l.status}${l.next_step ? ", next: " + l.next_step : ""}` })),
    ...m.goals.map(g => h("button", { class: "linkish small", onclick: () => apOpen("goals", g.id) }, `Related goal #${g.id}: ${g.title}`)));
}

// ---------------------------------------------------------------- memory (semantic search)
async function apMemory(soft) {
  const q = AP.recallQ || "";
  const d = await api("/api/recall?q=" + encodeURIComponent(q));
  if (unchanged("ap-memory", d, soft)) return null;
  const s = d.status;
  const input = h("input", { class: "input", value: q, placeholder: "Ask in your own words: who does our bookkeeping? that pricing idea from last month…" });
  input.onkeydown = (e) => { if (e.key === "Enter") { AP.recallQ = input.value; T.sig["ap-memory"] = ""; apRerender(); } };
  const rebuild = h("button", { class: "btn ghost", onclick: async () => { rebuild.disabled = true; rebuild.textContent = "Indexing…";
    const r = await apPost("/api/recall/sync", {}, null); if (r) toast(`Indexed: ${r.result.total} items`); T.sig["ap-memory"] = ""; apRerender(); } }, icon("layers", "sm"), "Update index");
  const label = { memory: "Memory", notes: "Note", graph: "Graph", reports: "Report" };
  const local = s.using === "local-hash";
  const open = (x) => x.source === "graph" ? (window.grOpen ? grOpen(x.ref) : showView("graph"))
    : x.source === "reports" ? openCard({ kind: "run", id: x.ref, title: x.title, agent_title: x.title.split(" · ")[0] }) : null;
  setTimeout(() => input.focus(), 0);
  return h("div", {},
    h("p", { class: "muted", text: "One search across your memories, notes and documents, the graph and every team report, by meaning and by keywords. Agents use it too (search_everything)." }),
    h("div", { class: "ap-bar" }, input, rebuild),
    h("div", { class: "br-stats" }, grStat(s.total, "items indexed"), ...Object.entries(s.by_source || {}).map(([k, v]) => grStat(v, label[k] || k)),
      grStat(local ? "Built-in" : s.using.replace(/^ollama\//, ""), local ? "embedding (private)" : "embedding model")),
    local ? h("p", { class: "muted small", text: "Using Argus's built-in embedding: private and instant, matches word variants. For real meaning-based search, install a local embedding model: ollama pull nomic-embed-text (Argus picks it up by itself)." }) : null,
    s.error ? h("div", { class: "ap-note warn" }, icon("alert", "sm"), h("span", { text: "The embedding model failed, so the built-in one is used: " + s.error })) : null,
    q ? (d.hits.length ? h("div", { class: "ap-hits" }, ...d.hits.map(x => h("div", { class: "ap-hit", onclick: () => open(x) },
      h("div", {}, h("span", { class: "pilltag muted-pill", text: label[x.source] }), " ", h("b", { text: x.title }),
        h("span", { class: "muted small", text: ` · ${Math.round(x.similarity * 100)}% match${x.keyword ? " · keywords" : ""}` })),
      h("div", { class: "small", text: x.snippet })))) : h("p", { class: "muted", text: "Nothing found." })) : null);
}

// ---------------------------------------------------------------- learning (lessons from outcomes)
async function apLearning(soft) {
  const d = await api("/api/learning");
  if (unchanged("ap-learning", d, soft)) return null;
  const st = d.settings;
  const sw = (key, label) => h("label", { class: "ap-check" }, switchEl(st[key], async (v) => { await api("/api/learning", { method: "PATCH", body: { [key]: v } }); toast("Saved"); T.sig["ap-learning"] = ""; apRerender(); }), h("span", { text: label }));
  const pct = (x) => x.n ? Math.round(x.rate * 100) + "%" : "–";
  const agents = Object.entries(d.agents).sort((a, b) => b[1].n - a[1].n);
  const models = Object.entries(d.models).sort((a, b) => b[1].n - a[1].n);
  const byAgent = {};
  for (const l of d.lessons) (byAgent[l.agent] = byAgent[l.agent] || []).push(l);
  const lesson = (l) => h("div", { class: "ap-lesson" + (l.active ? "" : " off") },
    switchEl(l.active, async (v) => { await api(`/api/learning/lessons/${l.id}`, { method: "PATCH", body: { active: v } }); T.sig["ap-learning"] = ""; apRerender(); }),
    h("span", { class: "ap-lesson-t", text: l.text }),
    h("span", { class: "muted small", text: l.source === "owner" ? "yours" : `learned${l.weight > 1 ? " ×" + l.weight : ""}` }),
    h("button", { class: "btn tiny ghost", title: "Edit", onclick: async () => { const t = prompt("Lesson", l.text); if (t === null) return;
      const r = await api(`/api/learning/lessons/${l.id}`, { method: "PATCH", body: { text: t } }); if (r.error) toast(r.error, true); T.sig["ap-learning"] = ""; apRerender(); } }, icon("edit", "sm")),
    h("button", { class: "btn tiny ghost", title: "Delete", onclick: async () => { await api(`/api/learning/lessons/${l.id}`, { method: "DELETE" }); T.sig["ap-learning"] = ""; apRerender(); } }, icon("trash", "sm")));
  const who = h("select", { class: "input ap-time" }, h("option", { value: "all", text: "Everyone" }), ...(T.agents || []).map(a => h("option", { value: a.id, text: a.title })));
  const txt = h("input", { class: "input", placeholder: "Teach a rule, e.g. Sign emails as Sadad. Never use exclamation marks." });
  const add = async () => { const r = await apPost("/api/learning/lessons", { agent: who.value, text: txt.value }, "Lesson added"); if (r) { T.sig["ap-learning"] = ""; apRerender(); } };
  txt.onkeydown = (e) => { if (e.key === "Enter") add(); };
  return h("div", {},
    h("p", { class: "muted", text: "Every draft you approve, edit or reject teaches Argus. Your edits and rejection notes become lessons that go into that teammate's instructions; the drafts you approve per model guide the router; alerts you dismiss or act on tune each watch." }),
    h("div", { class: "ap-bar" }, sw("enabled", "Learn from my decisions"), sw("models", "Prefer models I approve more"), sw("watches", "Tune watch scores")),
    h("div", { class: "section-title", text: "Lessons" }),
    h("div", { class: "ap-bar" }, who, txt, h("button", { class: "btn primary", onclick: add }, icon("plus", "sm"), "Add")),
    d.lessons.length ? h("div", {}, ...Object.entries(byAgent).map(([a, ls]) => h("div", { class: "ap-lessons" },
      h("div", { class: "ap-bar" }, h("b", { text: a === "all" ? "Everyone" : agentName(a) }), h("span", { class: "spacer" }),
        a !== "all" ? h("button", { class: "btn tiny ghost", title: "Learn again from the latest decisions", onclick: async (e) => { e.target.disabled = true;
          const r = await apPost(`/api/learning/distill/${a}`, {}); if (r) toast(r.added ? `${r.added} lesson${r.added === 1 ? "" : "s"} learned` : "Nothing new to learn"); T.sig["ap-learning"] = ""; apRerender(); } }, icon("sparkles", "sm"), "Relearn") : null),
      ...ls.map(lesson)))) : h("p", { class: "muted", text: "No lessons yet. They appear after you edit or reject a few drafts, or add your own above." }),
    h("div", { class: "section-title", text: "How often you approve" }),
    agents.length ? h("table", { class: "ap-table" }, h("thead", {}, h("tr", {}, ...["Teammate", "Decisions", "Approved", "Edited", "Rejected", "Approval", "Reviews"].map(x => h("th", { text: x })))),
      h("tbody", {}, ...agents.map(([a, x]) => h("tr", {}, h("td", { text: agentName(a) }), h("td", { text: String(x.n) }), h("td", { text: String(x.approved) }),
        h("td", { text: String(x.edited) }), h("td", { text: String(x.rejected) }), h("td", { text: pct(x) }),
        h("td", { text: x.reviews ? `${x.reviews.ok} ok / ${x.reviews.revise} revise` : "–" }))))) : h("p", { class: "muted", text: "No decisions recorded yet." }),
    models.length ? h("table", { class: "ap-table" }, h("thead", {}, h("tr", {}, ...["Brain", "Decisions", "Approval"].map(x => h("th", { text: x })))),
      h("tbody", {}, ...models.map(([m, x]) => h("tr", {}, h("td", { text: m }), h("td", { text: String(x.n) }), h("td", { text: pct(x) }))))) : null,
    d.recent.length ? h("details", { class: "ap-log" }, h("summary", { text: "Recent decisions" }),
      h("ul", {}, ...d.recent.map(e => h("li", {}, h("span", { class: "muted", text: ago(e.ts) + " · " }), `${e.outcome} ${e.kind} by ${agentName(e.agent)}: ${e.title}`, e.note ? h("span", { class: "muted", text: ` (“${e.note}”)` }) : null)))) : null);
}

// ---------------------------------------------------------------- apps (desktop control)
async function apApps(soft) {
  const d = await api("/api/desktop");
  if (unchanged("ap-apps", d, soft)) return null;
  const save = async (body, msg) => { const r = await api("/api/desktop", { method: "PATCH", body }); toast(r.error || msg || "Saved", !!r.error); T.sig["ap-apps"] = ""; apRerender(); };
  const on = switchEl(d.enabled, (v) => save({ enabled: v }, v ? "Desktop app control is on: every action still asks you first" : "Desktop app control is off"));
  const allowed = h("textarea", { class: "input", rows: 2, placeholder: "Empty = any app that isn't blocked. Or list apps, one per line: Notes, Numbers, Mail" });
  allowed.value = d.allowed.join("\n");
  const blockedTa = h("textarea", { class: "input", rows: 2, placeholder: "Apps Argus may never operate, one per line" });
  blockedTa.value = d.blocked.join("\n");
  const viewer = h("div", {});
  const look = async (name) => { viewer.replaceChildren(h("p", { class: "muted" }, h("span", { class: "spin" }), ` Reading ${name}…`));
    const t = await api("/api/desktop/read?app_name=" + encodeURIComponent(name));
    if (t.error) { viewer.replaceChildren(h("div", { class: "ap-note warn" }, icon("alert", "sm"), h("span", { text: t.error }))); return; }
    viewer.replaceChildren(h("b", { text: `${t.app} — ${t.title}` }), h("pre", { class: "ap-tree", text: t.items.filter(i => i.name || i.value || !/group|unknown/i.test(i.role)).slice(0, 150)
      .map(i => `${"  ".repeat(Math.min(i.depth, 6))}[${i.id}] ${String(i.role).replace(/^AX/, "").toLowerCase()} ${i.name ? JSON.stringify(i.name) : ""}${i.value ? " = " + JSON.stringify(String(i.value).slice(0, 60)) : ""}`).join("\n") })); };
  return h("div", {},
    h("p", { class: "muted", text: "Argus can operate the native apps on this computer (Notes, Numbers, Mail, Finder…) the way it operates the browser: read a window's controls, then click, type, press keys and pick menu items. Use it from the chat, e.g. \"add these three items to my Groceries note\"." }),
    h("div", { class: "ap-bar" }, h("label", { class: "ap-check" }, on, h("span", { text: "Let Argus operate desktop apps" })), h("span", { class: "spacer" }), h("span", { class: "muted small", text: "Platform: " + d.platform })),
    h("div", { class: "ap-note" }, icon("shield", "sm"), h("span", { text: "Every click, keystroke and menu choice asks you first. Terminals, system settings, password managers, keychains and script editors are always blocked; Argus never types into password fields or types secrets; team agents never operate apps unattended. macOS asks once for Accessibility (and Screen Recording for screenshots)." })),
    d.error ? h("div", { class: "ap-note warn" }, icon("alert", "sm"), h("span", { text: d.error })) : null,
    h("div", { class: "ap-row3" }, apField("Only these apps", allowed), apField("Never these apps", blockedTa)),
    h("div", { class: "ap-bar" }, h("span", { class: "spacer" }), h("button", { class: "btn primary", onclick: () => save({ allowed: allowed.value, blocked: blockedTa.value }) }, "Save lists")),
    d.enabled ? h("div", { class: "section-title", text: "Open apps" }) : null,
    d.enabled ? h("div", { class: "ap-apps" }, ...d.apps.map(a => h("button", { class: "chip" + (a.blocked ? " off" : ""), disabled: a.blocked, title: a.blocked ? "Blocked" : "See what Argus sees in this app",
      onclick: () => look(a.name) }, a.name, a.front ? " ·" : ""))) : null,
    viewer,
    h("details", { class: "ap-log" }, h("summary", { text: "Always blocked" }), h("p", { class: "muted small", text: d.always_blocked.join(", ") })));
}

window.renderAutopilot = renderAutopilot;
