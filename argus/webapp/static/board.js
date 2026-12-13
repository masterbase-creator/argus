"use strict";
/* Argus Board: everything your teammates have queued, are working on, need from you, and have finished.
   Projects are your teams. Uses the helpers from app.js and team.js (h, icon, api, renderMd, modal, agentIcon, ago, fileChips). */

const B = { project: store.get("boardProject", ""), q: "", qTimer: null, tab: store.get("boardTab", "work") };
// The Board is where all work shows up: single jobs (Work), long-running goals, today's briefing and alerts from watches.
const BOARD_TABS = [["work", "Work", "kanban"], ["goals", "Goals", "target"], ["recipes", "Recipes", "layers"], ["today", "Today", "sun"], ["alerts", "Alerts", "radar"]];
// "Today" is the owner's own day (their inbox and calendar): nobody else sees it.
const boardTabList = () => BOARD_TABS.filter(([k]) => k !== "today" || (S.state?.me || { role: "owner" }).role === "owner");
function boardTab(t) { if (!boardTabList().some(([k]) => k === t)) t = "work"; B.tab = t; store.set("boardTab", t); if (T.view === "board") renderBoard(); else showView("board"); }
window.boardTab = boardTab;
function boardTabs() {
  return h("div", { class: "seg" }, ...boardTabList().map(([k, l, ic]) => h("button", { class: B.tab === k ? "on" : "", onclick: () => boardTab(k) },
    icon(ic, "sm"), " " + l, k === "alerts" && B.alerts ? h("span", { class: "count-badge info", text: String(B.alerts) }) : null)));
}
async function renderBoardPanel(soft) {
  AP.host = renderBoard;
  const tab = B.tab, fn = { goals: apGoals, recipes: apRecipes, today: apToday, alerts: apWatches }[tab];
  const body = await fn(soft);
  if (body === null || T.view !== "board" || B.tab !== tab) return;
  const sub = { goals: "Work that takes many steps and maybe days. Argus plans it, hands each step to a teammate and keeps going through restarts.",
    recipes: "Automations you save and reuse: a few steps, each done by a teammate, each handing its result to the next. Run them when you like or on a schedule.",
    today: "Your day: meetings with prep, what needs you, deadlines at risk, hot alerts and what the team did.",
    alerts: "What your watches noticed, scored for how much it matters to you. Turn any alert into a goal." }[B.tab];
  $("page").replaceChildren(h("div", { class: "page-inner" }, pageHead("Board", sub, boardTabs()), body));
}
const COLS = [
  { key: "todo", title: "To do", dot: "c-slate", empty: "Nothing queued. Give a teammate a job from its chat." },
  { key: "working", title: "Working", dot: "c-violet", empty: "No one is working right now." },
  { key: "needs", title: "Needs you", dot: "c-amber", empty: "Nothing is waiting for you." },
  { key: "done", title: "Done", dot: "c-green", empty: "Finished work shows up here." },
];

async function renderBoard(soft) {
  if (!boardTabList().some(([k]) => k === B.tab)) B.tab = "work";
  if (B.tab !== "work" && window.apGoals) return renderBoardPanel(soft);
  AP.host = null;
  const qs = new URLSearchParams({ project: B.project, q: B.q });
  const d = await api("/api/board?" + qs);
  if (B.tab !== "work" || unchanged("board", d, soft) || T.view !== "board") return;
  const page = $("page");
  const keepSearch = document.activeElement?.id === "boardSearch";

  const search = h("div", { class: "search board-search" }, icon("search", "sm"),
    h("input", { id: "boardSearch", placeholder: "Search work", value: B.q, autocomplete: "off",
      oninput: (e) => { clearTimeout(B.qTimer); B.qTimer = setTimeout(() => { B.q = e.target.value.trim(); renderBoard(); }, 250); } }));
  const chip = (id, label, n, ic) => h("button", { class: "proj-chip" + (B.project === id ? " active" : ""),
    onclick: () => { B.project = id; store.set("boardProject", id); renderBoard(); } },
    ic ? icon(ic, "sm") : null, h("span", { text: label }), n ? h("small", { text: String(n) }) : null);
  const projects = h("div", { class: "proj-row" }, chip("", "All projects", 0, "layers"),
    ...d.projects.map(p => chip(p.id, p.name, p.done, p.icon)));
  const current = d.projects.find(p => p.id === B.project);

  const cols = h("div", { class: "board" }, ...COLS.map(c => {
    const cards = d.columns[c.key] || [];
    return h("section", { class: "board-col", "aria-label": c.title },
      h("div", { class: "col-head" }, h("span", { class: "col-dot " + c.dot }), h("b", { text: c.title }), h("span", { class: "col-count", text: String(cards.length) })),
      h("div", { class: "col-cards" }, ...(cards.length ? cards.map(boardCard) : [h("p", { class: "col-empty", text: c.empty })])));
  }));

  page.replaceChildren(h("div", { class: "page-inner" },
    pageHead("Board", current?.goal ? `${current.name}: ${current.goal}` : "Every job your teammates take on, from queued to finished.", boardTabs(), search),
    projects, cols));
  if (keepSearch) { const s = $("boardSearch"); s.focus(); s.setSelectionRange(s.value.length, s.value.length); }
}

function boardCard(c) {
  const a = { icon: c.icon, dept: c.dept };
  const status = c.status === "failed" ? h("span", { class: "pilltag deny", text: "Didn't finish" })
    : c.status === "running" ? h("span", { class: "pilltag running" }, h("span", { class: "spin" }), "Working")
    : c.status === "pending" ? h("span", { class: "pilltag ask", text: c.tainted ? "Review carefully" : "Waiting" })
    : c.status === "ok" ? h("span", { class: "pilltag allow" }, icon("check", "sm"), "Done")
    : c.kind === "goal" ? h("span", { class: "pilltag " + (c.status === "needs_you" ? "ask" : c.status === "done" ? "allow" : "running") },
        `${c.progress.done}/${c.progress.total} steps`) : null;
  const meta = h("div", { class: "card-meta" },
    h("span", { class: "muted", text: c.status === "queued" && c.when > new Date().toISOString() ? until(c.when) : ago(c.when) }),
    c.files?.length ? h("span", { class: "pilltag muted-pill", title: c.files.join(", ") }, icon("file", "sm"), String(c.files.length)) : null,
    c.drafts ? h("span", { class: "pilltag muted-pill", title: "Drafts sent to Approvals" }, icon("send", "sm"), String(c.drafts)) : null,
    h("span", { class: "spacer" }), status);
  return h("button", { class: "card " + c.kind, onclick: () => openCard(c) },
    h("div", { class: "card-who" }, agentIcon(a), h("span", { text: c.agent_title })),
    h("div", { class: "card-title", text: c.title }),
    c.summary ? h("div", { class: "card-sum", text: c.summary }) : null, meta);
}

function openCard(c) {
  if (c.kind === "approval") return showView("approvals");
  if (c.kind === "task") return window.openMate ? openMate(c.agent) : null;
  if (c.kind === "goal") return window.apOpen ? apOpen("goals", c.goal) : null;
  modal(async (box, close) => {
    box.classList.add("wide");
    const body = h("div", { class: "md" }, h("p", { class: "muted", text: "Loading…" }));
    box.append(h("div", { class: "card-who big" }, agentIcon({ icon: c.icon, dept: c.dept }), h("span", { text: c.agent_title })),
      h("h2", { text: c.title }), body);
    const r = await api("/api/team/runs/" + encodeURIComponent(c.id));
    renderMd(body, r.report || r.error || "_No report._");
    const ev = h("div", {});
    box.append(...[fileChips(r.files), ev,
      h("div", { class: "modal-actions" },
        h("button", { class: "btn ghost", title: "The claims in this report, their sources and confidence, and any conflicts", onclick: async (e) => {
          e.currentTarget.disabled = true; ev.replaceChildren(h("p", { class: "muted", text: "Finding the claims…" }));
          const d = await api(`/api/evidence/report/${encodeURIComponent(c.id)}`, { method: "POST", body: {} });
          ev.replaceChildren(h("div", { class: "section-title", text: "Evidence" }), ...(d.claims?.length ? d.claims.map(x => apClaim(x, true))
            : [h("p", { class: "muted", text: d.error || "No checkable claims found (or no model to read them)." })])); } }, icon("shield", "sm"), "Evidence"),
        h("button", { class: "btn ghost", title: "Turn this job into a reusable skill (you approve it first)", onclick: async (e) => {
          e.currentTarget.disabled = true; toast("Writing a skill from this run…");
          const d = await api("/api/factory", { method: "POST", body: { run: c.id } });
          if (d.error) return toast(d.error, true);
          close(); apOpen("factory"); apDraft(d); } }, icon("sparkles", "sm"), "Save as skill"),
        r.outbox?.length ? h("button", { class: "btn", onclick: () => { close(); showView("approvals"); } }, icon("inbox", "sm"), `${r.outbox.length} in Approvals`) : null,
        window.openMate ? h("button", { class: "btn primary", onclick: () => { close(); openMate(c.agent); } }, icon("message", "sm"), "Open chat with " + c.agent_title) : null)].filter(Boolean));
  });
}
