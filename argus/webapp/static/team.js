"use strict";
/* Argus Team: your AI company. Views: Team (agents + activity), Approvals (outbox), Leads (CRM).
   Uses the helpers from app.js (h, icon, api, toast, renderMd, modal, $). Agent output is rendered only via renderMd. */

const T = { sig: {}, view: "chat", data: null, timer: null, approvalsTab: "pending", leadFilter: "", leadQuery: "", openRun: null,
  teamTab: store.get("teamTab", "all"), mate: null, mates: [], act: { q: "", agent: "", status: "", items: [], next: null, more: false, days: [] } };
const HUES = { Leadership: "h-violet", Admin: "h-slate", Sales: "h-green", Marketing: "h-pink", Research: "h-blue",
  Finance: "h-amber", Support: "h-teal", Tech: "h-indigo", DevOps: "h-orange", Production: "h-red", Personal: "h-iris",
  Acquisition: "h-green", Social: "h-pink" };
const CONN = {
  github: { icon: "git", blurb: "Agents read issues and pull requests and draft issues and comments. The Software Engineer changes code in a sandboxed copy of the repo and sends you a pull request to approve. Argus never pushes to your branches and never merges.",
    fields: [["token", "Fine-grained access token", "github_pat_…", "secret"], ["repos", "Repos agents may use (one per line)", "acme/website\nacme/api", "lines"],
      ["git_name", "Commit author name", "Argus"], ["git_email", "Commit author email", "you@users.noreply.github.com"]],
    help: ["Open github.com/settings/personal-access-tokens and choose Generate new token.", "Repository access: Only select repositories, and pick the repos above.",
      "Permissions: Contents, Issues and Pull requests set to Read and write (Metadata is read-only automatically)."] },
  stripe: { icon: "card", blurb: "Finance and the Chief of Staff see balance, revenue, MRR, failed payments and overdue invoices. Read-only: Argus never charges, refunds or changes anything.",
    fields: [["key", "Restricted API key", "rk_live_…", "secret"]],
    help: ["Open dashboard.stripe.com/apikeys and choose Create restricted key.", "Set Read on Balance, Charges, Customers, Invoices and Subscriptions. For payment links the Closer prepares, also set Write on Prices, Products and Payment Links. Everything else: None.", "Paste the rk_live_ key here. Use an rk_test_ key to try it on test data. Payment links always wait for your approval."] },
  slack: { icon: "hash", blurb: "Agents read the channels you list and draft messages for you to approve. Argus can also post its alerts (drafts waiting, site down) to one channel.",
    fields: [["token", "Bot token", "xoxb-…", "secret"], ["channels", "Channels agents may use (one per line)", "general\nsales", "lines"], ["notify_channel", "Alerts channel (optional)", "argus-alerts"]],
    help: ["Open api.slack.com/apps, choose Create New App, then From scratch.", "OAuth & Permissions > Bot Token Scopes: channels:read, channels:history, groups:read, groups:history, chat:write.",
      "Install it to your workspace, copy the Bot User OAuth Token, then type /invite @YourApp in each channel."] },
  calendar: { icon: "calendar", blurb: "Agents see your agenda (read-only) and propose meetings. When you approve, the invite is emailed from your mailbox, so it lands in both calendars. Sending invites needs Email connected.",
    fields: [["ics_url", "Private iCal link", "https://calendar.google.com/calendar/ical/…/basic.ics", "secret"], ["timezone", "Your timezone", "Asia/Dhaka"]],
    help: ["Google: Settings > your calendar > Integrate calendar > Secret address in iCal format.", "Outlook: Settings > Calendar > Shared calendars > Publish a calendar > ICS link.",
      "Anyone with this link can read your calendar, so Argus stores it encrypted and never shows it again."] },
  reddit: { icon: "radar", blurb: "The Community Scout reads Reddit with no account at all: it runs your watch list (Company > Watch for) every two hours, F5Bot-style, and ranks new posts by buying intent. Connect an app to reply from your account. At most a few replies a day, never twice in one thread.",
    fields: [["client_id", "App client id", "e.g. a1B2c3D4e5F6g7", ""], ["client_secret", "App secret", "", "secret"], ["daily_replies", "Replies per day (max)", "5", ""]],
    help: ["Reading needs nothing: leave this empty and the Scout still finds posts.", "To reply: open reddit.com/prefs/apps, choose create another app, type web app, and set the redirect uri to the address shown below.",
      "Paste the client id (under the app name) and secret here, Save, then click Sign in with Reddit."],
    extra: (c) => redditExtra(c) },
  x: { icon: "x2", blurb: "The Social Media Manager reads your mentions and messages and drafts posts and replies. Replies to people who didn't mention you, and DMs to people who didn't write first, are never automatic. X's API is paid: search and DMs need a plan that includes them.",
    fields: [["api_key", "API key (consumer key)", "", ""], ["api_secret", "API key secret", "", "secret"], ["access_token", "Access token", "", "secret"], ["access_secret", "Access token secret", "", "secret"], ["daily_posts", "Posts per day (max)", "15", ""]],
    help: ["Open developer.x.com, create a Project and an App, and buy a plan that includes posting (and search/DMs if you want them).", "App settings > User authentication: set App permissions to Read and write and Direct message.",
      "Keys and tokens: copy the API key and secret, then generate the Access token and secret for your own account, and paste all four here."] },
  meta: { icon: "share", blurb: "Agents read your Facebook Page and linked Instagram: comments, Messenger and posts, and draft replies and posts. Messenger replies only within 24 hours of the person's last message (Meta's rule).",
    fields: [["page_token", "Page or system-user access token", "EAAG…", "secret"], ["page_id", "Page id (optional if the token has one Page)", "1234567890", ""], ["daily_posts", "Actions per day (max)", "15", ""]],
    help: ["Easiest: business.facebook.com > Settings > Users > System users > Add, give it your Page (and Instagram account), then Generate token with pages_show_list, pages_read_engagement, pages_manage_posts, pages_manage_engagement, pages_messaging, instagram_basic, instagram_manage_comments and instagram_content_publish.",
      "Paste the token here and click Save & test: Argus finds the Page token and the linked Instagram account.", "A system-user token doesn't expire. Argus encrypts it and never shows it again."] },
};
function redditExtra(c) {
  const box = h("div", { class: "conn-extra" });
  api("/api/connectors/reddit/redirect").then(r => box.replaceChildren(
    h("div", { class: "field span2" }, h("label", { text: "Redirect uri for your Reddit app" }), h("div", { class: "copy-row" }, h("code", { text: r.redirect_uri }),
      h("button", { class: "btn small ghost", onclick: () => { navigator.clipboard.writeText(r.redirect_uri); toast("Copied"); } }, icon("copy", "sm"), "Copy"))),
    c.client_id && c.client_secret_set ? h("a", { class: "btn" + (c.connected ? "" : " primary"), href: "/api/oauth/reddit/start" }, icon("radar", "sm"),
      c.connected ? `Signed in as u/${c.username || "?"} · sign in again` : "Sign in with Reddit") : null));
  return box;
}
const STATUS_TXT = { ok: "Done", error: "Failed", timeout: "Timed out", needs_setup: "Needs setup", skipped: "Skipped", running: "Working", limited: "Paused: usage limit" };
const LEAD_LABEL = { new: "New", researched: "Researched", qualified: "Qualified", contacted: "Contacted", replied: "Replied", meeting: "Meeting",
  proposal: "Proposal", won: "Won", lost: "Lost", do_not_contact: "Do not contact" };

function ago(iso) {
  if (!iso) return ""; const s = (Date.now() - new Date(iso)) / 1000;
  if (s < 60) return "just now"; if (s < 3600) return Math.floor(s / 60) + "m ago"; if (s < 86400) return Math.floor(s / 3600) + "h ago";
  return Math.floor(s / 86400) + "d ago";
}
function until(iso) {
  if (!iso) return ""; const d = new Date(iso), s = (d - Date.now()) / 1000;
  if (s < 3600) return "in " + Math.max(1, Math.round(s / 60)) + "m";
  if (s < 86400 && d.getDate() === new Date().getDate()) return "today " + d.toTimeString().slice(0, 5);
  return d.toLocaleDateString(undefined, { weekday: "short" }) + " " + d.toTimeString().slice(0, 5);
}
const agentById = (id) => (T.data?.agents || []).find(a => a.id === id) || (T.mates || []).find(a => a.id === id);
const agentName = (id) => agentById(id)?.title || (id === "monitor" ? "Uptime monitor" : id === "owner" ? "You" : id);
function agentIcon(a, size) { return h("span", { class: "ag-ic " + (HUES[a?.dept] || "h-slate") + (size ? " " + size : "") }, icon(a?.icon || "activity", size === "lg" ? null : "sm")); }
function switchEl(on, onchange, title) {
  const b = h("button", { class: "switch" + (on ? " on" : ""), role: "switch", "aria-checked": String(!!on), title });
  b.onclick = (e) => { e.stopPropagation(); const v = !b.classList.contains("on"); b.classList.toggle("on", v); b.setAttribute("aria-checked", String(v)); onchange(v); };
  return b;
}

function unchanged(view, data, soft) {
  const sig = JSON.stringify(data); const same = soft && T.sig[view] === sig; T.sig[view] = sig; return same;
}

// ---------------------------------------------------------------- views
function showView(v, quiet) {
  if (T.view !== v) $("page").scrollTop = 0;
  T.view = v;
  if (v !== "mate") T.mate = null;
  document.querySelectorAll("#sideNav .nav-item").forEach(b => b.classList.toggle("active", b.dataset.view === v));
  renderMates();
  const chat = v === "chat";
  $("chat").classList.toggle("hidden", !chat); $("composerWrap").classList.toggle("hidden", !chat);
  $("page").classList.toggle("hidden", chat);
  document.querySelectorAll("#personaBtn, #brainBtn").forEach(b => b.closest(".dropdown").classList.toggle("hidden", !chat));
  clearInterval(T.timer);
  if (!chat) {
    if (!quiet) history.replaceState(null, "", "#" + v);
    render(); T.timer = setInterval(() => { const ae = document.activeElement;
      if (!document.hidden && !document.querySelector(".backdrop") && (!$("page").contains(ae) || ae.closest(".mate-composer"))) render(true); }, 6000);
  }
  closeSide();
}
$("sideNav").onclick = (e) => { const b = e.target.closest(".nav-item"); if (b) showView(b.dataset.view); };

async function render(soft) {
  if (T.view === "team") return renderTeam(soft);
  if (T.view === "board") return renderBoard(soft);
  if (T.view === "approvals") return renderApprovals(soft);
  if (T.view === "leads") return renderLeads(soft);
  if (T.view === "browser" && window.renderBrowser) return renderBrowser(soft);
  if (T.view === "graph" && window.renderGraph) return renderGraph(soft);
  if (T.view === "autopilot" && window.renderAutopilot) return renderAutopilot(soft);
  if (T.view === "mate") return renderMate(soft);
}
function pageHead(title, sub, ...right) {
  return h("div", { class: "page-head" }, h("div", {}, h("h1", { text: title }), sub ? h("p", { class: "sub", text: sub }) : null), h("div", { class: "page-actions" }, ...right));
}

// ---------------------------------------------------------------- pulse (sidebar badge)
async function pulse() {
  try {
    const p = await api("/api/pulse");
    const c = $("approvalCount"); c.textContent = p.pending; c.classList.toggle("hidden", !p.pending);
    $("teamLive").classList.toggle("hidden", !p.current);
    if (p.unread !== T.lastUnread || p.current !== T.lastCurrent || !T.mates.length) { T.lastUnread = p.unread; T.lastCurrent = p.current; loadMates(); }
  } catch (_) {}
}

// ---------------------------------------------------------------- sidebar: teammates, like chats
async function loadMates() {
  const m = await api("/api/team/mates"); if (Array.isArray(m)) { T.mates = m; renderMates(); }
}
function renderMates() {
  const list = $("mateList"); if (!list) return;
  const open = store.get("matesOpen", true);
  $("mates").classList.toggle("closed", !open);
  const unread = T.mates.reduce((n, m) => n + (m.unread || 0), 0);
  const badge = $("mateUnread"); badge.textContent = unread; badge.classList.toggle("hidden", !unread);
  const mates = T.mates.filter(m => m.enabled || m.unread);
  const groups = {}; mates.forEach(m => (groups[m.team] ||= { name: m.team_name, items: [] }).items.push(m));
  const multi = Object.keys(groups).length > 1;
  list.replaceChildren(...Object.values(groups).flatMap(g => [multi ? h("div", { class: "mate-group", text: g.name }) : null,
    ...g.items.map(m => h("button", { class: "mate" + (T.view === "mate" && T.mate === m.id ? " active" : "") + (m.unread ? " unread" : ""), title: m.title, onclick: () => openMate(m.id) },
      agentIcon(m), h("span", { class: "mate-name", text: m.title }), m.working ? h("span", { class: "spin sm", title: "Working" }) : null,
      m.unread ? h("span", { class: "count-badge info", text: m.unread }) : null))].filter(Boolean)));
}
$("matesHead").onclick = () => { store.set("matesOpen", !store.get("matesOpen", true)); renderMates(); };
function openMate(id) {
  T.mate = id; T.sig.mate = null; T.mateBuilt = null; history.replaceState(null, "", "#mate/" + id); showView("mate", true);
}
window.openMate = openMate;
setInterval(() => { if (!document.hidden) pulse(); }, 10000); pulse();

// ---------------------------------------------------------------- Team view
async function renderTeam(soft) {
  const d = await api("/api/team");
  if (d.error || T.view !== "team") return;
  T.data = d;
  if (!T.actBox) { T.actBox = h("div", { class: "activity" }); loadActivity(); }
  else if (soft && !T.act.more && !T.actBox.contains(document.activeElement)) loadActivity(true);
  if (unchanged("team", [d, T.teamTab], soft)) return;  // re-rendering identical data would only swallow clicks
  const page = $("page"); const scroll = page.scrollTop;
  const st = d.status, c = d.counts;
  if (T.teamTab !== "all" && !d.teams.some(t => t.id === T.teamTab)) T.teamTab = "all";
  const statusChip = h("span", { class: "status-chip " + (st.running ? "on" : "off") }, h("span", { class: "dot " + (st.running ? "on" : "off") }),
    st.running ? (st.current ? `${agentName(st.current.agent)} is working…` : st.service ? "Running 24/7" : "Running") : "Stopped");
  const startStop = st.running
    ? h("button", { class: "btn", onclick: async () => { await api("/api/team/stop", { method: "POST", body: {} }); toast("Team stopped"); setTimeout(renderTeam, 800); } }, icon("power", "sm"), "Stop")
    : h("button", { class: "btn primary", onclick: async () => { await api("/api/team/start", { method: "POST", body: {} }); toast("Team started"); setTimeout(renderTeam, 1500); } }, icon("play", "sm"), "Start team");
  const head = pageHead("Your AI company", `${d.agents.filter(a => a.enabled).length} agents working for you. ` + ({ full: "Full authority: they act without asking, within the hard limits.", sandbox: "Code runs freely; anything outgoing waits for your approval." }[d.settings.authority] || "Nothing goes out without your approval."),
    statusChip, startStop,
    h("button", { class: "btn", onclick: () => openCompany("company") }, icon("building", "sm"), "Company"),
    h("button", { class: "btn", onclick: () => openCompany("connections") }, icon("plug", "sm"), "Connections"),
    h("button", { class: "icon-btn", title: "Team settings", onclick: () => openCompany("team") }, icon("sliders")));

  const steps = [["Brain", !!S.brain, () => openOnboarding()], ["Company profile", d.setup.company, () => openCompany("company")],
    ["Email", d.setup.email, () => openCompany("email")], ["Sites to monitor", d.setup.sites, () => openCompany("company")],
    ["24/7 mode", st.service, () => openCompany("team")]];
  const setup = steps.every(s => s[1]) ? null : h("div", { class: "setup-card" },
    h("div", {}, h("b", { text: "Finish setting up your company" }), h("p", { class: "hint", text: "Agents that need something missing wait instead of guessing. Each step takes a minute." })),
    h("div", { class: "setup-steps" }, steps.map(([label, ok, fn]) => h("button", { class: "setup-step" + (ok ? " ok" : ""), onclick: ok ? null : fn },
      h("span", { class: "tick" }, ok ? icon("check", "sm") : null), label))));

  const rest = (d.limits || [])[0];
  const restCard = rest ? h("div", { class: "limit-card" }, icon("pause"), h("div", {},
      h("b", { text: `${brainName(rest.brain)} hit its usage limit. The team rests until ${fmtTime(rest.until)}${rest.guessed ? " (estimated)" : ""}.` }),
      h("small", { text: `${d.waiting} task${d.waiting === 1 ? "" : "s"} will continue then, from where they stopped. ` + (d.settings.fallback_brain ? "Other brains you connected keep working meanwhile." : "Allow another brain to stand in under Team settings.") })),
    h("button", { class: "btn small", onclick: async () => { await api("/api/team/limits/clear", { method: "POST", body: {} }); toast("Trying again now"); renderTeam(); } }, "Try now")) : null;

  const upEntries = Object.entries(d.uptime || {}); const up = upEntries.filter(([, v]) => v.up).length;
  const nextA = d.agents.filter(a => a.next_run).sort((a, b) => a.next_run.localeCompare(b.next_run))[0];
  const stat = (ic, label, value, sub, fn, cls) => h(fn ? "button" : "div", { class: "stat" + (cls ? " " + cls : ""), onclick: fn },
    h("div", { class: "stat-k" }, icon(ic, "sm"), label), h("div", { class: "stat-v", text: value }), h("div", { class: "stat-s", text: sub }));
  const stats = h("div", { class: "stats" },
    stat("inbox", "Waiting for you", String(c.pending), c.pending ? "Review drafts and requests" : "All clear", () => showView("approvals"), c.pending ? "attn" : ""),
    stat("activity", "Runs today", String(c.runs_today), `${c.queued} task${c.queued === 1 ? "" : "s"} queued`),
    stat("target", "Pipeline", String(c.leads), `${c.open_deals} in conversation · ${c.won} won`, () => showView("leads")),
    upEntries.length ? stat("server", "Sites", `${up}/${upEntries.length} up`, upEntries.find(([, v]) => !v.up)?.[0] || "All healthy", null, up < upEntries.length ? "bad" : "")
      : stat("clock", "Next up", nextA ? until(nextA.next_run) : "—", nextA ? nextA.title : "No schedules"));

  const tabs = h("div", { class: "seg team-tabs" }, [["all", "Everyone"], ...d.teams.map(t => [t.id, t.name])].map(([k, l]) =>
    h("button", { class: T.teamTab === k ? "on" : "", onclick: () => { T.teamTab = k; store.set("teamTab", k); renderTeam(); } }, l)));
  const curTeam = d.teams.find(t => t.id === T.teamTab);
  const shown = d.agents.filter(a => T.teamTab === "all" || a.team === T.teamTab);
  const teamGoal = curTeam && !curTeam.builtin ? h("div", { class: "team-goal" }, icon(curTeam.icon || "users", "sm"), h("span", {}, h("b", { text: "Goal: " }), curTeam.goal),
    h("button", { class: "btn small ghost danger", onclick: async () => { if (!confirm(`Delete the team "${curTeam.name}"? Its custom teammates are removed; built-in ones move back to the company.`)) return;
      const r = await api(`/api/teams/${curTeam.id}`, { method: "DELETE" }); if (r.error) return toast(r.error, true); T.teamTab = "all"; toast("Team deleted"); renderTeam(); loadMates(); } }, icon("trash", "sm"), "Delete team")) : null;
  const grid = h("div", { class: "agents" }, shown.map(agentCard),
    h("button", { class: "agent add-agent", onclick: () => openNewMate(curTeam && !curTeam.builtin ? curTeam.id : "company") }, icon("plus", "lg"), h("b", { text: "Add a teammate" }), h("small", { text: "Any job: give it a mission, a routine and tools" })));
  page.replaceChildren(h("div", { class: "page-inner" }, head, restCard, setup, stats,
    h("div", { class: "section-title row-title" }, h("span", { text: "Agents" }), h("span", { class: "spacer" }), tabs,
      h("button", { class: "btn small", onclick: openNewTeam }, icon("plus", "sm"), "New team")), teamGoal, grid,
    h("div", { class: "section-title", text: "Activity" }), T.actBox));
  page.scrollTop = scroll;
}
const brainName = (b) => ({ "claude-code": "Claude", chatgpt: "ChatGPT" }[String(b).split("/")[0]] || b);
function fmtTime(iso) { const d = new Date(iso); return d.toDateString() === new Date().toDateString() ? d.toTimeString().slice(0, 5) : d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }) + " " + d.toTimeString().slice(0, 5); }

function agentCard(a) {
  const working = a.working;
  let line;
  if (!a.enabled) line = h("span", { class: "muted", text: "Off" });
  else if (working) line = h("span", { class: "working" }, h("span", { class: "spin" }), "Working…");
  else if (a.unmet.length) line = h("span", { class: "warn-txt" }, icon("alert", "sm"), "Needs: " + a.unmet[0].replace(/ \(.*\)/, ""));
  else line = h("span", { class: "muted", text: a.next_run ? "Next " + until(a.next_run) : "Manual only" });
  const last = a.last; const unread = T.data?.unread?.[a.id] || 0;
  const card = h("div", { class: "agent" + (a.enabled ? "" : " off") + (working ? " busy" : "") },
    h("div", { class: "agent-top" }, agentIcon(a, "lg"), h("button", { class: "agent-name", title: "Open chat", onclick: () => openMate(a.id) }, h("b", { text: a.title }), h("small", { text: a.dept + ({ trusted: " · trusted", full: " · full authority" }[a.autonomy] || "") + (a.custom ? " · yours" : "") })),
      switchEl(a.enabled, async (v) => { await api(`/api/team/agents/${a.id}`, { method: "POST", body: { enabled: v } }); toast(`${a.title} ${v ? "on" : "off"}`); renderTeam(true); loadMates(); }, "On / off")),
    h("div", { class: "agent-line" }, line, a.pending ? h("button", { class: "mini-badge", onclick: () => showView("approvals"), text: `${a.pending} waiting` }) : null,
      a.queued ? h("span", { class: "mini-badge muted-badge", text: `${a.queued} queued` }) : null,
      unread ? h("button", { class: "mini-badge info", onclick: () => openMate(a.id), text: `${unread} new` }) : null),
    h("p", { class: "agent-last" + (last ? "" : " muted") }, last ? [h("span", { class: "pilltag " + statusCls(last.status), text: STATUS_TXT[last.status] || last.status }), " ",
      h("span", { class: "muted", text: ago(last.finished || last.started) + " · " }), plain(last.summary)] : a.mission.split(". ")[0] + "."),
    h("div", { class: "agent-actions" },
      h("button", { class: "btn small", onclick: () => openMate(a.id) }, icon("message", "sm"), "Chat"),
      h("button", { class: "btn small ghost", onclick: () => runNow(a), disabled: working }, icon("play", "sm"), "Run now"),
      h("button", { class: "icon-btn", title: "Edit role", onclick: () => editAgent(a) }, icon("edit", "sm"))));
  return card;
}

// ---------------------------------------------------------------- Activity: every run, kept forever, searchable
async function loadActivity(soft, more) {
  const A = T.act; const box = T.actBox;
  const qs = new URLSearchParams({ limit: 30, q: A.q, agent: A.agent, status: A.status }); if (more && A.next) qs.set("before", A.next);
  const r = await api("/api/team/runs?" + qs);
  if (r.error) return;
  if (more) { A.items = A.items.concat(r.items); A.more = true; } else { if (soft && JSON.stringify(r.items) === JSON.stringify(A.items.slice(0, r.items.length)) && A.items.length === r.items.length) return; A.items = r.items; A.days = r.days || A.days; }
  A.next = r.next;
  drawActivity(box);
}
function drawActivity(box) {
  const A = T.act; const agents = T.data?.agents || [];
  if (!box.querySelector(".act-bar")) {
    const q = h("input", { class: "input", placeholder: "Search every report ever written… (words, a teammate, a date)", value: A.q });
    let tm; q.oninput = () => { clearTimeout(tm); tm = setTimeout(() => { A.q = q.value.trim(); A.more = false; loadActivity(); }, 300); };
    const who = h("select", { class: "input" }, h("option", { value: "", text: "All teammates" }), agents.map(a => h("option", { value: a.id, text: a.title, selected: a.id === A.agent })));
    who.onchange = () => { A.agent = who.value; A.more = false; loadActivity(); };
    const stat = h("select", { class: "input" }, [["", "Any result"], ["ok", "Done"], ["error", "Failed"], ["limited", "Paused (usage limit)"], ["needs_setup", "Needs setup"]].map(([v, l]) => h("option", { value: v, text: l, selected: v === A.status })));
    stat.onchange = () => { A.status = stat.value; A.more = false; loadActivity(); };
    box.append(h("div", { class: "act-bar" }, h("div", { class: "act-search" }, icon("search", "sm"), q), who, stat), h("div", { class: "act-days" }), h("div", { class: "runs" }), h("div", { class: "act-more" }));
  }
  const days = box.querySelector(".act-days");
  const max = Math.max(1, ...A.days.map(d => d.total));
  days.replaceChildren(...(A.days.length && !A.q ? [h("div", { class: "days-chart", title: "Runs per day, last 14 days" }, [...A.days].reverse().map(d => {
    const bar = h("i"); bar.style.height = Math.max(6, 100 * d.total / max) + "%"; if (d.failed) bar.classList.add("has-fail");
    return h("button", { class: "day", title: `${d.day}: ${d.total} runs${d.failed ? `, ${d.failed} failed` : ""}`, onclick: () => { const q = box.querySelector(".act-search input"); q.value = d.day; A.q = d.day; loadActivity(); } }, bar, h("small", { text: d.day.slice(8) }));
  }))] : []));
  const list = box.querySelector(".runs"); const rows = []; let lastDay = "";
  for (const r of A.items) {
    const day = (r.started || "").slice(0, 10);
    if (day !== lastDay) { rows.push(h("div", { class: "day-head", text: dayLabel(day) + " · " + A.items.filter(x => (x.started || "").startsWith(day)).length + (A.next ? "+" : "") })); lastDay = day; }
    rows.push(runRow(r));
  }
  list.replaceChildren(...(rows.length ? rows : [h("div", { class: "empty" }, icon("activity", "lg"), h("b", { text: A.q || A.agent || A.status ? "Nothing matches" : "No runs yet" }),
    h("span", { text: A.q ? "Every report is kept forever; try other words or a date like 2026-10-14." : "Click Run now on any agent, or start the team and they'll work on their schedules." }))]));
  box.querySelector(".act-more").replaceChildren(A.next ? h("button", { class: "btn ghost", onclick: () => loadActivity(false, true) }, "Show older") : A.items.length > 10 ? h("small", { class: "muted", text: "That's everything." }) : "");
}
function dayLabel(day) {
  if (!day) return ""; const d = new Date(day + "T12:00"); const today = new Date(); const y = new Date(Date.now() - 864e5);
  if (d.toDateString() === today.toDateString()) return "Today"; if (d.toDateString() === y.toDateString()) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: d.getFullYear() === today.getFullYear() ? undefined : "numeric" });
}
const statusCls = (s) => s === "ok" ? "allow" : s === "error" || s === "timeout" ? "deny" : "ask";
const plain = (md) => (md || "").replace(/^>\s?/gm, "").replace(/[#*_`\[\]]/g, "").replace(/\(https?:[^)]+\)/g, "").replace(/\s+/g, " ").trim().slice(0, 200);

async function runNow(a) {
  const r = await api(`/api/team/agents/${a.id}/run`, { method: "POST", body: {} });
  r.error ? toast(r.error, true) : toast(`${a.title} is on it`); setTimeout(() => renderTeam(true), 1200);
}
function assign(a) {
  modal((box, close) => {
    const ta = h("textarea", { class: "input", rows: 5, placeholder: ASSIGN_PH[a.id] || "Describe the task, with any context they need…" });
    box.append(h("div", { class: "modal-title" }, agentIcon(a, "lg"), h("div", {}, h("h2", { text: "Assign to " + a.title }), h("p", { class: "sub", text: a.mission.split(". ")[0] + "." }))),
      ta, h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"),
        h("button", { class: "btn primary", onclick: async () => {
          if (!ta.value.trim()) return ta.focus();
          const r = await api(`/api/team/agents/${a.id}/run`, { method: "POST", body: { task: ta.value } });
          if (r.error) return toast(r.error, true); toast(`Task #${r.task} sent to ${a.title}`); close(); setTimeout(() => renderTeam(true), 1200);
        } }, icon("send", "sm"), "Send task")));
    ta.focus();
  });
}
const ASSIGN_PH = {
  leadgen: "e.g. Find 10 boutique hotels in Lisbon that could use our booking tool, and draft intro emails.",
  sales: "e.g. Draft a proposal outline for lead #4 based on their last email.",
  marketing: "e.g. Write a LinkedIn launch post for our new pricing, plus 3 X posts.",
  research: "e.g. What are competitors charging for their pro plans? Make a comparison table.",
  finance: "e.g. Summarise this month's invoices from my notes and flag anything overdue.",
  support: "e.g. Write a help article answering the top 5 questions customers asked this week.",
  engineering: "e.g. Compare Postgres vs. SQLite for our scale, with a recommendation.",
  devops: "e.g. Check all our sites and tell me which certificates expire soon.",
  chief: "e.g. What should I focus on this week? Check every department.",
  assistant: "e.g. Find flights Dhaka → Singapore next Friday under $400 and a hotel near Marina Bay.",
};

function runRow(r) {
  const a = agentById(r.agent);
  const open = T.openRun === r.id;
  const body = h("div", { class: "run-body" + (open ? "" : " hidden") });
  const fill = () => {
    const md = h("div", { class: "md" }); renderMd(md, r.report || r.error || "_No report._");
    body.replaceChildren(...[md, fileChips(r.files),
      r.error && r.report ? h("div", { class: "err", text: r.error }) : null,
      r.steps?.length ? h("div", { class: "run-steps" }, r.steps.map(s => h("span", { class: "run-step " + (s.status || ""), title: s.reason || s.args || "" },
        icon(toolInfo(s.name)[0], "sm"), toolInfo(s.name)[1]))) : null,
      h("div", { class: "run-meta" }, r.model ? h("span", { text: brainLabel(r.model) }) : null, r.tainted ? h("span", { class: "pilltag ask", text: "read external content" }) : null,
        r.outbox?.length ? h("button", { class: "linkish", onclick: () => showView("approvals"), text: `${r.outbox.length} item(s) sent to Approvals →` }) : null)].filter(Boolean));
  };
  if (open) fill();
  const row = h("div", { class: "run" + (open ? " open" : "") },
    h("button", { class: "run-head", onclick: () => { const now = body.classList.toggle("hidden"); T.openRun = now ? null : r.id; row.classList.toggle("open", !now); if (!now) fill(); } },
      agentIcon(a), h("div", { class: "run-title" }, h("b", { text: a?.title || r.agent }),
        h("span", { class: "muted", text: (r.kind === "scheduled" ? "Scheduled" : r.kind === "task" ? "Task" : "Manual") + " · " + ago(r.started) })),
      h("span", { class: "run-sum", text: r.status === "running" ? "Working…" : plain(r.report || r.error) }),
      r.files?.length ? h("span", { class: "pilltag muted-pill", title: r.files.join(", ") }, icon("file", "sm"), String(r.files.length)) : null,
      h("span", { class: "pilltag " + statusCls(r.status), text: STATUS_TXT[r.status] || r.status }), h("span", { class: "chev" }, icon("chevron", "sm"))), body);
  return row;
}

function fileChips(files) {
  return files?.length ? h("div", { class: "file-row" }, files.map(f => h("a", { class: "file-chip", href: "/api/files/" + encodeURIComponent(f), target: "_blank", rel: "noopener" }, icon("file", "sm"), h("span", { text: f })))) : null;
}

function editAgent(a) {
  modal((box, close) => {
    const presets = T.data.schedule_presets.includes(a.schedule) ? T.data.schedule_presets : [a.schedule, ...T.data.schedule_presets];
    const sched = h("select", { class: "input" }, presets.map(p => h("option", { value: p, text: p, selected: p === a.schedule })), h("option", { value: "__custom", text: "Custom (cron)…" }));
    const cron = h("input", { class: "input hidden", placeholder: "Cron, e.g. 0 9 * * 1-5" });
    sched.onchange = () => cron.classList.toggle("hidden", sched.value !== "__custom");
    const brain = h("select", { class: "input" }, h("option", { value: "", text: "Team default" }), S.state.brains.map(b => h("option", { value: b.value, text: brainLabel(b.value), selected: b.value === a.brain })));
    const auto = h("select", { class: "input" }, h("option", { value: "supervised", text: "Same as the team setting", selected: !["trusted", "full"].includes(a.autonomy) }),
      h("option", { value: "trusted", text: "Runs code in the sandbox without asking", selected: a.autonomy === "trusted" }),
      h("option", { value: "full", text: "Full authority: never waits for approval", selected: a.autonomy === "full" }));
    const teamSel = h("select", { class: "input" }, (T.data?.teams || []).map(t => h("option", { value: t.id, text: t.name, selected: t.id === a.team })));
    const mission = h("textarea", { class: "input", rows: 4 }); mission.value = a.mission;
    const routine = h("textarea", { class: "input", rows: 5 }); routine.value = a.routine;
    const tools = new Set(a.tools);
    const chips = h("div", { class: "tool-chips" }, T.data.tools.map(t => {
      const b = h("button", { class: "chip" + (tools.has(t) ? " on" : ""), title: t }, icon(toolInfo(t)[0], "sm"), toolInfo(t)[1].replace(/^(Searched|Checked|Read|Ran|Found|Created|Looked at|Saved to|Updated|Added|Drafted|Asked|Handed off|Forgot) /, "").replace(/^an? /, ""));
      b.onclick = () => { tools.has(t) ? tools.delete(t) : tools.add(t); b.classList.toggle("on"); }; return b;
    }));
    const f = (label, el, hint) => h("div", { class: "field" }, h("label", { text: label }), el, hint ? h("small", { class: "hint", text: hint }) : null);
    box.append(h("div", { class: "modal-title" }, agentIcon(a, "lg"), h("div", {}, h("h2", { text: a.title }), h("p", { class: "sub", text: a.dept }))),
      h("div", { class: "grid2" }, f("Schedule", h("div", {}, sched, cron)), f("Brain", brain), f("Team", teamSel),
        f("Autonomy", auto, "The team's authority level applies unless you raise it here.")),
      f("Mission", mission), f("Routine (what it does on each scheduled run)", routine), f("Tools", chips),
      h("div", { class: "modal-actions" }, a.custom ? h("button", { class: "btn ghost danger", onclick: async () => { if (!confirm(`Remove ${a.title}? Its reports stay searchable.`)) return;
          const r = await api(`/api/team/agents/${a.id}`, { method: "DELETE" }); if (r.error) return toast(r.error, true); toast(a.title + " removed"); close(); if (T.mate === a.id) showView("team"); else renderTeam(); loadMates(); } }, icon("trash", "sm"), "Remove") : null,
        h("span", { class: "spacer" }), h("button", { class: "btn ghost", onclick: close }, "Cancel"), h("button", { class: "btn primary", onclick: async () => {
        const body = { schedule: sched.value === "__custom" ? cron.value : sched.value, brain: brain.value || null, autonomy: auto.value,
          mission: mission.value, routine: routine.value, tools: [...tools], team: teamSel.value };
        const r = await api(`/api/team/agents/${a.id}`, { method: "POST", body });
        if (r.error) return toast(r.error, true); toast("Saved"); close(); render(true); loadMates();
      } }, "Save")));
  });
}

// ---------------------------------------------------------------- your own teammates and teams
function toolChips(selected) {
  const tools = new Set(selected || []);
  const el = h("div", { class: "tool-chips" }, (T.data?.tools || []).map(t => {
    const b = h("button", { class: "chip" + (tools.has(t) ? " on" : ""), title: t }, icon(toolInfo(t)[0], "sm"), toolInfo(t)[1].replace(/^(Searched|Checked|Read|Ran|Found|Created|Looked at|Saved to|Updated|Added|Drafted|Asked|Handed off|Forgot|Made|Prepared|Scored|Proposed|Cloned|Listed|Edited|Wrote) /, "").replace(/^an? /, ""));
    b.onclick = () => { tools.has(t) ? tools.delete(t) : tools.add(t); b.classList.toggle("on"); }; return b;
  }));
  return { el, get: () => [...tools] };
}
async function openNewMate(teamId) {
  if (!T.data) T.data = await api("/api/team");
  modal((box, close) => {
    const f = (label, el, hint, cls) => h("div", { class: "field" + (cls ? " " + cls : "") }, h("label", { text: label }), el, hint ? h("small", { class: "hint", text: hint }) : null);
    const title = h("input", { class: "input", placeholder: "e.g. LinkedIn Prospector, Recruiter, Bookkeeper" });
    const dept = h("input", { class: "input", placeholder: "e.g. Sales" });
    const ic = h("select", { class: "input" }, (T.data.icons || ["sparkles"]).map(i => h("option", { value: i, text: i })));
    const teamSel = h("select", { class: "input" }, T.data.teams.map(t => h("option", { value: t.id, text: t.name, selected: t.id === teamId })));
    const sched = h("select", { class: "input" }, T.data.schedule_presets.map(p => h("option", { value: p, text: p })));
    const mission = h("textarea", { class: "input", rows: 3, placeholder: "What this teammate owns and how it behaves, in two or three sentences." });
    const routine = h("textarea", { class: "input", rows: 4, placeholder: "What it does on each scheduled run, step by step. Name the tools it should use." });
    const tools = toolChips(["web_search", "fetch_url", "get_datetime", "delegate", "ask_owner"]);
    box.classList.add("wide");
    box.append(h("h2", { text: "Add a teammate" }), h("p", { class: "sub", text: "Any job you can describe. It follows the same safety rules as the built-in team." }),
      h("div", { class: "grid2" }, f("Name or job title", title), f("Department", dept), f("Team", teamSel), f("Schedule", sched), f("Icon", ic)),
      f("Mission", mission), f("Routine", routine), f("Tools", tools.el, "Only what the job needs. Tools that send or publish follow your authority level."),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), h("button", { class: "btn primary", onclick: async () => {
        const r = await api("/api/team/agents", { method: "POST", body: { title: title.value, dept: dept.value, icon: ic.value, team: teamSel.value, schedule: sched.value,
          mission: mission.value, routine: routine.value, tools: tools.get() } });
        if (r.error) return toast(r.error, true); toast(`${r.title} joined the team`); close(); loadMates(); openMate(r.id);
      } }, icon("plus", "sm"), "Add teammate")));
    title.focus();
  });
}
async function openNewTeam() {
  const tpls = await api("/api/teams/templates");
  modal((box, close) => {
    box.classList.add("wide");
    const tabs = h("div", { class: "seg" }); const body = h("div", { class: "nt-body" });
    let tab = "templates";
    const go = (t) => { tab = t; tabs.querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.t === t)); draw(); };
    [["templates", "Start from a template"], ["describe", "Describe the goal"], ["blank", "Blank team"]].forEach(([k, l]) => tabs.append(h("button", { "data-t": k, onclick: () => go(k) }, l)));
    const created = (r) => { if (r.error) return toast(r.error, true); toast(`Team "${r.name}" created`); close(); T.teamTab = r.id; store.set("teamTab", r.id); loadMates(); showView("team"); };
    const draw = () => {
      if (tab === "templates") {
        body.replaceChildren(h("div", { class: "tpl-grid" }, Object.entries(tpls).map(([k, t]) => h("div", { class: "tpl" },
          h("div", { class: "tpl-head" }, h("span", { class: "ag-ic h-iris" }, icon(t.icon)), h("b", { text: t.name })), h("p", { class: "muted small", text: t.goal }),
          h("ul", { class: "tpl-members" }, t.members.map(m => h("li", {}, icon(m.icon, "sm"), h("span", {}, h("b", { text: m.title }), " · " + m.schedule)))),
          h("button", { class: "btn primary small", onclick: async (e) => { e.target.disabled = true; created(await api("/api/teams", { method: "POST", body: { template: k } })); } }, icon("plus", "sm"), "Create this team")))));
      } else if (tab === "describe") {
        const goal = h("textarea", { class: "input", rows: 4, placeholder: "e.g. Find small German clinics that need a booking system, talk to them on LinkedIn, Reddit and email, and book demos with me." });
        const out = h("div");
        const design = h("button", { class: "btn primary", onclick: async () => {
          if (goal.value.trim().length < 10) return goal.focus();
          design.disabled = true; out.replaceChildren(h("div", { class: "typing" }, h("i"), h("i"), h("i")), h("small", { class: "muted", text: " Designing your team…" }));
          const r = await api("/api/teams/design", { method: "POST", body: { goal: goal.value } }); design.disabled = false;
          if (r.error) return out.replaceChildren(h("div", { class: "err", text: r.error }));
          const name = h("input", { class: "input" }); name.value = r.name; const g = h("textarea", { class: "input", rows: 2 }); g.value = r.goal;
          const members = r.members.map(m => ({ ...m, keep: true }));
          out.replaceChildren(h("div", { class: "grid2" }, h("div", { class: "field" }, h("label", { text: "Team name" }), name), h("div", { class: "field span2" }, h("label", { text: "Goal" }), g)),
            h("div", { class: "section-title", text: "Proposed teammates (untick to leave out; edit them after)" }),
            h("div", { class: "proposal" }, members.map(m => { const cb = h("input", { type: "checkbox", checked: true }); cb.onchange = () => m.keep = cb.checked;
              return h("label", { class: "prop-member" }, cb, h("span", { class: "ag-ic h-slate" }, icon(m.icon, "sm")), h("div", {}, h("b", { text: m.title }), h("small", { class: "muted", text: ` · ${m.dept} · ${m.schedule} · ${m.tools.length} tools` }), h("p", { class: "small", text: m.mission }))); })),
            h("div", { class: "modal-actions" }, h("button", { class: "btn primary", onclick: async () => created(await api("/api/teams", { method: "POST", body: { name: name.value, goal: g.value, members: members.filter(m => m.keep) } })) }, icon("check", "sm"), "Create team")));
        } }, icon("sparkles", "sm"), "Design my team");
        body.replaceChildren(h("div", { class: "field" }, h("label", { text: "What should this team achieve?" }), goal), h("div", { class: "modal-actions" }, design), out);
        goal.focus();
      } else {
        const name = h("input", { class: "input", placeholder: "e.g. Hiring" }); const goal = h("textarea", { class: "input", rows: 3, placeholder: "What the team is for" });
        body.replaceChildren(h("div", { class: "field" }, h("label", { text: "Name" }), name), h("div", { class: "field" }, h("label", { text: "Goal" }), goal),
          h("div", { class: "modal-actions" }, h("button", { class: "btn primary", onclick: async () => created(await api("/api/teams", { method: "POST", body: { name: name.value, goal: goal.value } })) }, "Create team")));
      }
    };
    box.append(h("h2", { text: "New team" }), h("p", { class: "sub", text: "A team is a group of teammates with one goal. Each member gets that goal in its instructions." }), tabs, body);
    go("templates");
  });
}

// ---------------------------------------------------------------- one teammate: a chat thread
async function renderMate(soft) {
  const id = T.mate; if (!id) return showView("team");
  const page = $("page");
  if (T.mateBuilt !== id) {
    T.mateBuilt = id; T.sig.mate = null;
    const ta = h("textarea", { class: "input", rows: 1, placeholder: "Message this teammate: ask something, give a task, or say what to change…" });
    const send = h("button", { class: "send", title: "Send", disabled: true }, icon("arrowUp"));
    const grow = () => { ta.style.height = "auto"; ta.style.height = Math.min(220, ta.scrollHeight) + "px"; send.disabled = !ta.value.trim(); };
    ta.oninput = grow;
    const submit = async () => {
      const text = ta.value.trim(); if (!text) return;
      send.disabled = true; const r = await api(`/api/team/agents/${id}/thread`, { method: "POST", body: { text } });
      if (r.error) { send.disabled = false; return toast(r.error, true); }
      ta.value = ""; grow(); T.sig.mate = null; T.mateStick = true; renderMate();
    };
    send.onclick = submit; ta.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); } };
    T.mateEls = { head: h("div", { class: "mate-head" }), list: h("div", { class: "mthread" }), extra: h("div", { class: "mate-extra" }),
      composer: h("div", { class: "mate-composer" }, h("div", { class: "composer" }, ta, h("div", { class: "composer-bar" }, h("small", { class: "muted", text: "Enter to send · it replies when it has done the work" }), h("span", { class: "spacer" }), send))) };
    page.replaceChildren(h("div", { class: "page-inner narrow mate-page" }, T.mateEls.head, T.mateEls.list, T.mateEls.extra, T.mateEls.composer));
    T.mateStick = true; setTimeout(() => ta.focus(), 50);
  }
  const [d, th] = await Promise.all([api("/api/team"), api(`/api/team/agents/${id}/thread`)]);
  if (T.view !== "mate" || T.mate !== id) return;
  if (th.error) { toast("That teammate doesn't exist any more", true); return showView("team"); }
  T.data = d;
  const a = agentById(id); if (!a) return showView("team");
  if (unchanged("mate", [a, th], soft)) return;
  if (soft && T.mateEls.extra.querySelector(".ob-card.dirty, textarea:focus, input:focus")) return;
  const nearBottom = page.scrollHeight - page.scrollTop - page.clientHeight < 160;
  const status = !a.enabled ? "Off" : a.working ? "Working…" : a.unmet.length ? "Needs: " + a.unmet[0].replace(/ \(.*\)/, "") : a.next_run ? "Next scheduled run " + until(a.next_run) : "Works when you message it";
  const team = d.teams.find(t => t.id === a.team);
  T.mateEls.head.replaceChildren(agentIcon(a, "lg"), h("div", { class: "mh-name" }, h("b", { text: a.title }),
      h("small", { text: [a.dept, team && !team.builtin ? team.name : null, status].filter(Boolean).join(" · ") })),
    h("span", { class: "spacer" }),
    h("button", { class: "btn small", onclick: () => runNow(a), disabled: a.working }, icon("play", "sm"), "Run routine"),
    h("button", { class: "icon-btn", title: "Edit role", onclick: () => editAgent(a) }, icon("edit", "sm")),
    switchEl(a.enabled, async (v) => { await api(`/api/team/agents/${a.id}`, { method: "POST", body: { enabled: v } }); toast(`${a.title} ${v ? "on" : "off"}`); renderMate(); loadMates(); }, "On / off"));
  const msgs = th.messages;
  T.mateEls.list.replaceChildren(...(msgs.length ? [th.more ? h("div", { class: "muted small center", text: "Older messages are in Activity (search finds them all)." }) : null, ...msgs.map(m => mateMsg(m, a))] :
    [h("div", { class: "empty" }, agentIcon(a, "lg"), h("b", { text: `This is your chat with ${a.title}` }), h("span", { text: a.mission.split(". ")[0] + ". Its scheduled reports appear here too, so this is its whole history with you." }))]).filter(Boolean));
  const tasks = th.tasks.filter(t => t.status === "queued" || t.status === "running");
  T.mateEls.extra.replaceChildren(...[
    tasks.length ? h("div", { class: "mate-tasks" }, tasks.map(t => h("div", { class: "mtask" }, t.status === "running" ? h("span", { class: "spin" }) : icon(t.not_before ? "pause" : "clock", "sm"),
      h("span", { text: t.status === "running" ? "Working on it…" : t.not_before ? `Paused by the usage limit. Continues ${fmtTime(t.not_before)}.` : "Queued: starts as soon as the team is free." })))) : null,
    th.pending.length ? h("div", { class: "section-title", text: "Waiting for you" }) : null, ...th.pending.map(approvalItem)].filter(Boolean));
  if (msgs.some(m => m.role === "agent") && (d.unread || {})[id]) { api(`/api/team/agents/${id}/read`, { method: "POST", body: {} }).then(loadMates); }
  if (T.mateStick || nearBottom) { page.scrollTop = page.scrollHeight; T.mateStick = false; }
}
function mateMsg(m, a) {
  if (m.role === "owner") return h("div", { class: "msg user" }, h("div", { class: "bubble", text: m.text }), h("small", { class: "muted mtime", text: ago(m.ts) }));
  const md = h("div", { class: "md" }); renderMd(md, m.text);
  const label = m.kind === "scheduled" ? "Scheduled run" : m.kind === "task" ? "Reply" : "Run";
  return h("div", { class: "msg assistant mmsg" }, agentIcon(a), h("div", { class: "body" },
    h("div", { class: "mmeta" }, h("b", { text: a.title }), h("span", { class: "muted", text: `${label} · ${ago(m.ts)}` }),
      m.status && m.status !== "ok" ? h("span", { class: "pilltag " + statusCls(m.status), text: STATUS_TXT[m.status] || m.status }) : null,
      m.tainted ? h("span", { class: "pilltag ask", title: "It read web pages, emails or other outside text during this run", text: "read outside content" }) : null),
    md, fileChips(m.files),
    m.outbox?.length ? h("button", { class: "linkish", onclick: () => showView("approvals"), text: `${m.outbox.length} item(s) went to Approvals →` }) : null));
}

// ---------------------------------------------------------------- company / email / team settings
async function openCompany(tab) {
  const [co, team] = await Promise.all([api("/api/company"), T.data ? Promise.resolve(T.data) : api("/api/team")]);
  modal((box, close) => {
    const tabs = h("div", { class: "tabs modal-tabs" }); const body = h("div", { class: "modal-body" });
    const go = (t) => { tab = t; tabs.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.dataset.tab === t)); draw(); };
    [["company", "building", "Company"], ["email", "mail", "Email"], ["connections", "plug", "Connections"], ["team", "sliders", "Team settings"]].forEach(([k, ic, label]) =>
      tabs.append(h("button", { class: "tab", "data-tab": k, onclick: () => go(k) }, icon(ic, "sm"), label)));
    const draw = () => {
      if (tab === "company") {
        const LBL = { one_liner: "What you do, in one sentence", ideal_customer: "Ideal customer (who buys, size, industry, role)", regions: "Regions you sell in",
          tone: "Brand tone", sender_name: "Emails are signed by", sender_title: "Their title", booking_link: "Meeting booking link", tech_stack: "Tech stack and providers",
          monitor_urls: "Sites to monitor (one per line)", goals: "Goals for this quarter",
          watch_keywords: "Watch for: what your future clients write online (one phrase per line)", watch_subreddits: "Subreddits to watch (optional; empty = all of Reddit)" };
        const PH = { name: "Acme Ltd", website: "https://acme.com", one_liner: "We help small clinics fill empty appointment slots with automated reminders.",
          products: "Products, plans and prices", ideal_customer: "Private clinics with 3-20 doctors in the UK; decision maker: practice manager",
          regions: "UK, Ireland", competitors: "Competitor names and sites", tone: "Warm, plain English, no hype", booking_link: "https://cal.com/you/30min",
          tech_stack: "Next.js on Vercel, Postgres on Supabase, Stripe, Cloudflare", monitor_urls: "https://acme.com\nhttps://app.acme.com", goals: "20 new customers, launch v2",
          watch_keywords: "looking for a booking system for my clinic\nrecommend appointment software\nalternative to Calendly for doctors", watch_subreddits: "smallbusiness, medicine, physicaltherapy" };
        const big = ["one_liner", "products", "ideal_customer", "competitors", "tech_stack", "monitor_urls", "goals", "watch_keywords", "watch_subreddits", "notes"];
        const inputs = {};
        body.replaceChildren(h("p", { class: "hint", text: "Every agent reads this. The more specific it is, the better their work. Stored encrypted on this Mac." }),
          h("div", { class: "grid2" }, co.fields.map(k => { const el = big.includes(k) ? h("textarea", { class: "input", rows: 2, placeholder: PH[k] || "" }) : h("input", { class: "input", placeholder: PH[k] || "" });
            el.value = co.company[k] || ""; inputs[k] = el;
            return h("div", { class: "field" + (big.includes(k) ? " span2" : "") }, h("label", { text: LBL[k] || k[0].toUpperCase() + k.slice(1).replace("_", " ") }), el); })),
          h("div", { class: "modal-actions" }, h("button", { class: "btn primary", onclick: async () => {
            const data = {}; for (const k in inputs) data[k] = inputs[k].value;
            const r = await api("/api/company", { method: "POST", body: data }); if (r.error) return toast(r.error, true);
            co.company = r; toast("Company profile saved"); if (T.view === "team") renderTeam(true);
          } }, "Save company")));
      } else if (tab === "email") {
        const m = co.mail; const inputs = {};
        const PRESETS = { Gmail: ["imap.gmail.com", 993, "smtp.gmail.com", 465, "ssl"], "Outlook / Microsoft 365": ["outlook.office365.com", 993, "smtp.office365.com", 587, "starttls"],
          Fastmail: ["imap.fastmail.com", 993, "smtp.fastmail.com", 465, "ssl"], "iCloud": ["imap.mail.me.com", 993, "smtp.mail.me.com", 587, "starttls"],
          Zoho: ["imap.zoho.com", 993, "smtp.zoho.com", 465, "ssl"] };
        const inp = (k, ph, type) => { const el = h("input", { class: "input", placeholder: ph || "", type: type || "text", autocomplete: "off" }); el.value = k === "password" ? "" : (m[k] ?? ""); inputs[k] = el; return el; };
        const f = (label, el, cls) => h("div", { class: "field" + (cls ? " " + cls : "") }, h("label", { text: label }), el);
        const preset = h("select", { class: "input" }, h("option", { value: "", text: "Choose your provider…" }), Object.keys(PRESETS).map(p => h("option", { value: p, text: p })), h("option", { value: "custom", text: "Other (enter servers)" }));
        const result = h("div");
        preset.onchange = () => { const p = PRESETS[preset.value]; if (!p) return; [inputs.imap_host.value, inputs.imap_port.value, inputs.smtp_host.value, inputs.smtp_port.value, inputs.smtp_security.value] = p.map(String); };
        const sig = h("textarea", { class: "input", rows: 3, placeholder: "Best,\nSam Rahman\nFounder, Acme" }); sig.value = m.signature || ""; inputs.signature = sig;
        const sec = h("select", { class: "input" }, h("option", { value: "ssl", text: "SSL (port 465)" }), h("option", { value: "starttls", text: "STARTTLS (port 587)" })); sec.value = m.smtp_security || "ssl"; inputs.smtp_security = sec;
        body.replaceChildren(
          h("div", { class: "callout" }, icon("shield", "sm"), h("div", {}, h("b", { text: "How Argus uses your email" }),
            h("span", { text: " It reads your inbox read-only (never marks, moves or deletes). It sends only emails you approve, up to your daily limit. The password is encrypted with your Keychain key and never shown again." }))),
          h("div", { class: "grid2" }, f("Provider", preset, "span2"), f("Email address (login)", inp("username", "you@company.com")),
            f(m.password_set ? "App password (saved, leave blank to keep)" : "App password", inp("password", m.password_set ? "••••••••••••" : "Not your normal password", "password")),
            f("IMAP server", inp("imap_host", "imap.gmail.com")), f("IMAP port", inp("imap_port", "993")),
            f("SMTP server", inp("smtp_host", "smtp.gmail.com")), f("SMTP port", inp("smtp_port", "465")), f("SMTP security", sec),
            f("Daily send limit", inp("daily_limit", "30")), f("Send as (name)", inp("from_name", "Sam from Acme")), f("Send as (address, optional)", inp("from_address", "Same as login")),
            f("Signature", sig, "span2"), f("Your own address for the daily brief (optional)", inp("owner_email", "you@personal.com"), "span2")),
          h("p", { class: "hint", text: "Gmail: turn on 2-Step Verification, then create an App Password at myaccount.google.com/apppasswords. Outlook and iCloud have the same option." }),
          result,
          h("div", { class: "modal-actions" },
            h("button", { class: "btn", onclick: async () => { result.replaceChildren(h("div", { class: "typing" }, h("i"), h("i"), h("i"))); const r = await api("/api/mail/test", { method: "POST", body: {} });
              result.replaceChildren(h("div", { class: "test-row" }, ...["imap", "smtp"].map(k => h("span", { class: "pilltag " + (r[k] === "ok" ? "allow" : "deny"), text: `${k.toUpperCase()}: ${r[k] === "ok" ? "connected" : r[k]}` })))); } }, "Test connection"),
            h("button", { class: "btn primary", onclick: async () => {
              const data = {}; for (const k in inputs) data[k] = inputs[k].value;
              const r = await api("/api/mail", { method: "POST", body: data }); inputs.password.value = "";
              if (r.error) return toast(r.error, true); co.mail = r; toast(r.configured ? "Email connected" : "Saved (some fields still missing)"); if (T.view === "team") renderTeam(true);
            } }, "Save email")));
      } else if (tab === "connections") {
        connectionsPane(body);
      } else {
        const s = team.settings, svc = team.status.service;
        const brain = h("select", { class: "input" }, h("option", { value: "", text: "Same as chat (" + (S.brain ? brainLabel(S.brain) : "none") + ")" }),
          S.state.brains.map(b => h("option", { value: b.value, text: brainLabel(b.value), selected: b.value === s.brain })));
        const maxRuns = h("input", { class: "input", type: "number", min: 1, max: 500 }); maxRuns.value = s.max_runs_per_day;
        const timeout = h("input", { class: "input", type: "number", min: 1, max: 60 }); timeout.value = Math.round(s.run_timeout / 60);
        const tog = (label, sub, on, key) => h("div", { class: "toggle-row" }, h("div", {}, h("b", { text: label }), h("small", { text: sub })),
          switchEl(on, async (v) => { const r = await api("/api/team/settings", { method: "POST", body: { [key]: v } }); team.settings = r; toast("Saved"); }));
        const AUTH = [["ask", "Ask me", "Code and everything outgoing wait in Approvals."],
          ["sandbox", "Run code freely", "Code runs in the sandbox without asking. Emails, posts and PRs still wait for you."],
          ["full", "Full authority", "Nothing waits. Agents run code, send emails, post, open PRs and send invites on their own. The hard limits stay: sandboxed code, do-not-contact, daily email limit, secret scans, never a merge."]];
        const authBox = h("div", { class: "auth-levels" }, AUTH.map(([k, label, sub]) => h("button", { class: "auth-level" + ((s.authority || "ask") === k ? " on" : "") + (k === "full" ? " full" : ""),
          onclick: async () => { const r = await api("/api/team/settings", { method: "POST", body: { authority: k } }); if (r.error) return toast(r.error, true);
            team.settings = r; toast(label + (k === "full" ? ": agents act without asking" : "")); draw(); } },
          h("span", { class: "tick" }, (s.authority || "ask") === k ? icon("check", "sm") : null), h("div", {}, h("b", { text: label }), h("small", { text: sub })))));
        body.replaceChildren(
          h("div", { class: "section-title", text: "How much may your agents do alone?" }), authBox,
          h("div", { class: "service-card" + (svc ? " on" : "") }, icon("power"), h("div", {}, h("b", { text: svc ? "24/7 mode is on" : "Run 24/7 in the background" }),
            h("small", { text: svc ? "The team starts at login, restarts if it crashes, and keeps this Mac awake while it's plugged in." : "Installs a macOS background service: starts at login, restarts on crash, keeps the Mac awake on power." })),
            h("button", { class: "btn " + (svc ? "" : "primary"), onclick: async () => {
              const r = await api("/api/team/service", { method: "POST", body: { install: !svc } }); if (r.error) return toast(r.error, true);
              team.status.service = r.service; toast(r.service ? "24/7 mode on" : "24/7 mode off"); draw(); if (T.view === "team") setTimeout(() => renderTeam(true), 1500);
            } }, svc ? "Turn off" : "Turn on")),
          h("div", { class: "grid2" }, h("div", { class: "field" }, h("label", { text: "Team brain" }), brain),
            h("div", { class: "field" }, h("label", { text: "Max runs per day" }), maxRuns), h("div", { class: "field" }, h("label", { text: "Stop a run after (minutes)" }), timeout)),
          h("p", { class: "hint", text: "Subscriptions like Claude Pro have a 5-hour window and a weekly cap. When one runs out, the team pauses, saves the work in progress, and continues from the same point when it resets. A daily cap and a local model for routine agents stretch your quota." }),
          tog("Use another brain during a usage limit", "If you connected more than one (e.g. Claude and a local model), the others keep the team going while one rests.", s.fallback_brain, "fallback_brain"),
          tog("Pause all agents", "Scheduled runs and tasks wait until you resume.", s.paused, "paused"),
          tog("Mac notifications", "When drafts are waiting for you or a site goes down.", s.notify, "notify"),
          tog("Email me the morning brief", "The Chief of Staff's brief goes to your own address (set in Email).", s.digest_email, "digest_email"),
          h("div", { class: "modal-actions" }, h("button", { class: "btn primary", onclick: async () => {
            const r = await api("/api/team/settings", { method: "POST", body: { brain: brain.value || null, max_runs_per_day: +maxRuns.value, run_timeout: +timeout.value * 60 } });
            if (r.error) return toast(r.error, true); team.settings = r; toast("Team settings saved");
          } }, "Save")));
      }
    };
    box.classList.add("wide");
    box.append(h("h2", { text: "Company & team" }), h("p", { class: "sub", text: "What your agents know about the business, and how they work." }), tabs, body);
    go(tab || "company");
  });
}

// ---------------------------------------------------------------- Approvals view
async function renderApprovals(soft) {
  const page = $("page");
  if (soft && page.querySelector("textarea:focus, input:focus")) return;
  if (!T.data) T.data = await api("/api/team");
  const items = await api("/api/outbox?status=" + (T.approvalsTab === "pending" ? "pending" : "history"));
  if (T.view !== "approvals") return;  // the user moved on while this was loading
  const ids = T.approvalsTab + items.map(i => i.id + i.status).join(",");
  if (soft && (ids === T.lastIds || page.querySelector(".ob-card.dirty"))) return;  // never wipe your unsaved edits
  T.lastIds = ids;
  const pendingCount = T.approvalsTab === "pending" ? items.length : null;
  if (pendingCount !== null) { const c = $("approvalCount"); c.textContent = pendingCount; c.classList.toggle("hidden", !pendingCount); }
  const tabs = h("div", { class: "seg" }, [["pending", "Waiting"], ["history", "History"]].map(([k, l]) =>
    h("button", { class: T.approvalsTab === k ? "on" : "", onclick: () => { T.approvalsTab = k; renderApprovals(); } }, l)));
  const scroll = page.scrollTop;
  page.replaceChildren(h("div", { class: "page-inner narrow" }, pageHead("Approvals", "Everything your agents want to send or do. Nothing happens until you approve it.", tabs),
    items.length ? (T.approvalsTab === "pending" ? h("div", { class: "cards" }, items.map(approvalItem)) : h("div", { class: "history" }, items.map(historyRow)))
      : h("div", { class: "empty" }, icon(T.approvalsTab === "pending" ? "check" : "inbox", "lg"), h("b", { text: T.approvalsTab === "pending" ? "You're all caught up" : "No history yet" }),
        h("span", { text: T.approvalsTab === "pending" ? "Drafts, questions and requests from your agents will appear here." : "Approved and rejected items will appear here." }))));
  page.scrollTop = scroll;
}
const AUTO_TAG = (it) => it.auto ? h("span", { class: "pilltag allow", title: "Carried out automatically under full authority", text: "auto" }) : null;
const KIND = { email: ["mail", "Email"], post: ["megaphone", "Post"], tool: ["terminal", "Action"], question: ["help", "Question"], alert: ["bell", "Alert"],
  github: ["git", "GitHub"], pr: ["git", "Pull request"], slack: ["hash", "Slack"], event: ["calendar", "Meeting"],
  reddit: ["radar", "Reddit"], x: ["x2", "X"], meta: ["share", "Facebook/Instagram"], payment: ["card", "Payment link"], skill: ["sparkles", "New skill"] };

function approvalItem(it) {
  const a = agentById(it.agent); const p = it.payload; const [kic, klabel] = KIND[it.kind] || ["sparkles", it.kind];
  const card = h("div", { class: "ob-card k-" + it.kind, oninput: () => card.classList.add("dirty") });
  const busy = (on) => card.querySelectorAll("button, input, textarea").forEach(b => b.disabled = on);
  const done = (r, msg) => { if (r.error) { busy(false); return toast(r.error, true); } toast(msg); card.classList.add("leaving"); setTimeout(() => render(), 260); pulse(); };
  const approve = async (edits, msg) => { busy(true); done(await api(`/api/outbox/${it.id}/approve`, { method: "POST", body: { edits } }), msg); };
  const reject = async () => { const note = prompt("Reject. Optional feedback for the agent (it learns from this):", ""); if (note === null) return;
    busy(true); done(await api(`/api/outbox/${it.id}/reject`, { method: "POST", body: { note } }), "Rejected"); };
  const head = h("div", { class: "ob-head" }, h("span", { class: "kind" }, icon(kic, "sm"), klabel), agentIcon(a), h("b", { class: "ob-agent", text: agentName(it.agent) }),
    h("span", { class: "muted", text: ago(it.created) }), h("span", { class: "spacer" }),
    it.tainted ? h("span", { class: "pilltag ask", title: "The agent read web pages, emails or other outside text before making this. Check it carefully.", text: "after outside content" }) : null);
  card.append(head);
  if (it.error) card.append(h("div", { class: "err", text: "Last attempt failed: " + it.error }));
  if (it.kind === "email") {
    const to = h("input", { class: "input" }); to.value = p.to; const subj = h("input", { class: "input" }); subj.value = p.subject;
    const body = h("textarea", { class: "input mail-body", rows: Math.min(18, (p.body.match(/\n/g) || []).length + 4) }); body.value = p.body;
    card.append(h("div", { class: "mail" }, h("label", { class: "mrow" }, h("span", { text: "To" }), to), h("label", { class: "mrow" }, h("span", { text: "Subject" }), subj), body,
      h("small", { class: "muted", text: "Your signature is added when it's sent." + (p.lead_id ? ` Linked to lead #${p.lead_id}.` : "") })),
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({ to: to.value, subject: subj.value, body: body.value }, "Sent ✓") }, icon("send", "sm"), "Approve & send"),
        h("button", { class: "btn ghost", onclick: reject }, "Reject")));
  } else if (it.kind === "post") {
    const ta = h("textarea", { class: "input mail-body", rows: Math.min(18, (p.text.match(/\n/g) || []).length + 4) }); ta.value = p.text;
    card.append(h("div", { class: "ob-title", text: `${p.channel}${p.title ? ": " + p.title : ""}` }), ta,
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => { navigator.clipboard.writeText(ta.value); approve({ text: ta.value }, "Approved and copied. Paste it into " + p.channel); } }, icon("check", "sm"), "Approve & copy"),
        h("button", { class: "btn ghost", onclick: reject }, "Reject")));
  } else if (it.kind === "tool") {
    let pretty = p.args; try { const o = JSON.parse(p.args); pretty = o.code || o.command || JSON.stringify(o, null, 2); } catch (_) {}
    card.append(h("div", { class: "ob-title", text: `${agentName(it.agent)} wants to ${VERB[p.tool] || "use " + p.tool}` }),
      h("p", { class: "muted small", text: p.reason.replace(/ \(policy: \w+\)/, "") }), h("pre", { class: "ob-pre", text: pretty }),
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({}, "Approved. The agent continues with the result.") }, icon("check", "sm"), "Approve & run"),
        h("button", { class: "btn ghost", onclick: reject }, "Reject"), p.tool.startsWith("run_") ? h("span", { class: "sandbox-note" }, icon("shield", "sm"), "Runs in the sandbox") : null));
  } else if (it.kind === "question") {
    const ta = h("textarea", { class: "input", rows: 2, placeholder: "Your answer…" });
    card.append(h("div", { class: "ob-question", text: p.question }),
      p.options?.length ? h("div", { class: "opt-row" }, p.options.map(o => h("button", { class: "chip", onclick: () => approve({ answer: o }, "Answer sent") }, o))) : null, ta,
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => ta.value.trim() ? approve({ answer: ta.value }, "Answer sent") : ta.focus() }, icon("send", "sm"), "Send answer"),
        h("button", { class: "btn ghost", onclick: reject }, "Dismiss")));
  } else if (it.kind === "pr") {
    const title = h("input", { class: "input" }); title.value = p.title;
    const body = h("textarea", { class: "input mail-body", rows: Math.min(12, (p.body.match(/\n/g) || []).length + 3) }); body.value = p.body;
    const files = (p.stat || "").trim().split("\n").pop();
    card.append(h("div", { class: "ob-title" }, `${p.repo}: `, h("code", { text: p.branch }), " → ", h("code", { text: p.base })),
      h("div", { class: "mail" }, h("label", { class: "mrow" }, h("span", { text: "Title" }), title), body),
      h("details", { class: "pr-diff", open: (p.diff || "").length < 15000 || null }, h("summary", {}, icon("code", "sm"), "Changes · " + files), diffView(p.diff)),
      p.tests ? h("details", { class: "pr-diff" }, h("summary", {}, icon("terminal", "sm"), "Test run in the sandbox"), h("pre", { class: "ob-pre", text: p.tests })) : null,
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({ title: title.value, body: body.value }, "Pull request opened ✓") }, icon("git", "sm"), "Approve & open PR"),
        h("button", { class: "btn ghost", onclick: reject }, "Reject"), h("span", { class: "sandbox-note" }, icon("shield", "sm"), "Pushes a new branch only. You merge on GitHub.")));
  } else if (it.kind === "github") {
    const title = p.action === "issue" ? h("input", { class: "input" }) : null; if (title) title.value = p.title;
    const body = h("textarea", { class: "input mail-body", rows: Math.min(14, (p.body.match(/\n/g) || []).length + 3) }); body.value = p.body;
    card.append(h("div", { class: "ob-title", text: p.action === "issue" ? `New issue in ${p.repo}` : `Comment on ${p.repo}#${p.number}` }),
      h("div", { class: "mail" }, title ? h("label", { class: "mrow" }, h("span", { text: "Title" }), title) : null, body,
        p.labels?.length ? h("small", { class: "muted", text: "Labels: " + p.labels.join(", ") }) : null),
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({ title: title?.value, body: body.value }, p.action === "issue" ? "Issue created ✓" : "Comment posted ✓") },
        icon("git", "sm"), p.action === "issue" ? "Approve & create issue" : "Approve & comment"), h("button", { class: "btn ghost", onclick: reject }, "Reject")));
  } else if (it.kind === "slack") {
    const ta = h("textarea", { class: "input mail-body", rows: Math.min(14, (p.text.match(/\n/g) || []).length + 3) }); ta.value = p.text;
    card.append(h("div", { class: "ob-title", text: "Message for #" + p.channel }), ta,
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({ text: ta.value }, "Posted to #" + p.channel) }, icon("hash", "sm"), "Approve & post"),
        h("button", { class: "btn ghost", onclick: reject }, "Reject")));
  } else if (it.kind === "event") {
    const title = h("input", { class: "input" }); title.value = p.title;
    const start = h("input", { class: "input" }); start.value = p.start.slice(0, 16).replace("T", " ");
    const loc = h("input", { class: "input", placeholder: "Video link or address" }); loc.value = p.location || "";
    const notes = h("textarea", { class: "input", rows: 3, placeholder: "Agenda" }); notes.value = p.notes || "";
    card.append(h("div", { class: "ob-title", text: `Invite ${p.to} · ${p.minutes} min` }),
      p.conflicts?.length ? h("div", { class: "err", text: "Overlaps: " + p.conflicts.join(", ") }) : null,
      h("div", { class: "mail" }, h("label", { class: "mrow" }, h("span", { text: "Title" }), title), h("label", { class: "mrow" }, h("span", { text: "When" }), start),
        h("label", { class: "mrow" }, h("span", { text: "Where" }), loc), notes, h("small", { class: "muted", text: "Times are in your calendar's timezone. The invite is emailed from your mailbox, with a copy to you." })),
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({ title: title.value, start: start.value, location: loc.value, notes: notes.value }, "Invite sent ✓") },
        icon("calendar", "sm"), "Approve & send invite"), h("button", { class: "btn ghost", onclick: reject }, "Reject")));
  } else if (it.kind === "reddit") {
    const ta = h("textarea", { class: "input mail-body", rows: Math.min(16, (p.text.match(/\n/g) || []).length + 4) }); ta.value = p.text;
    const link = p.url || (p.post ? `https://www.reddit.com/comments/${p.post}` : "");
    card.append(h("div", { class: "ob-title" }, `Reply in r/${p.subreddit || "?"}` + (p.thing?.startsWith("t1_") ? " (to a comment)" : ""), " · ", link ? h("a", { href: link, target: "_blank", rel: "noopener noreferrer", text: "open thread" }) : null),
      p.manual ? h("small", { class: "muted", text: "Contains a link, so it always waits for you." }) : null, ta,
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({ text: ta.value }, "Posted on Reddit ✓") }, icon("radar", "sm"), "Approve & post"),
        h("button", { class: "btn ghost", onclick: reject }, "Reject"), p.lead_id ? h("span", { class: "muted small", text: `Lead #${p.lead_id}` }) : null));
  } else if (it.kind === "x") {
    const ta = h("textarea", { class: "input mail-body", rows: 4 }); ta.value = p.text; const cnt = h("small", { class: "muted" });
    const upd = () => { cnt.textContent = p.action === "dm" ? "" : `${ta.value.length}/280`; cnt.classList.toggle("warn-txt", ta.value.length > 280); }; ta.addEventListener("input", upd); upd();
    card.append(h("div", { class: "ob-title" }, p.action === "dm" ? `Direct message to user ${p.to}` : p.action === "reply" ? "Reply on X · " : "New post on X",
        p.reply_to ? h("a", { href: `https://x.com/i/status/${p.reply_to}`, target: "_blank", rel: "noopener noreferrer", text: "the post" }) : null),
      p.manual ? h("small", { class: "muted", text: "A reply to someone who didn't mention you: X's rules say a person decides." }) : null, ta, cnt,
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({ text: ta.value }, "Sent on X ✓") }, icon("x2", "sm"), "Approve & post"), h("button", { class: "btn ghost", onclick: reject }, "Reject")));
  } else if (it.kind === "meta") {
    const ta = h("textarea", { class: "input mail-body", rows: Math.min(14, (p.text.match(/\n/g) || []).length + 4) }); ta.value = p.text;
    const LBL = { page_post: "New Facebook post", comment_reply: "Reply to a Facebook comment", message: "Messenger reply", ig_reply: "Reply to an Instagram comment", ig_post: "New Instagram post" };
    card.append(h("div", { class: "ob-title", text: LBL[p.action] || p.action }), p.image_url ? h("small", { class: "muted", text: "Image: " + p.image_url }) : null, ta,
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({ text: ta.value }, "Done ✓") }, icon("share", "sm"), "Approve & publish"), h("button", { class: "btn ghost", onclick: reject }, "Reject")));
  } else if (it.kind === "payment") {
    const amt = h("input", { class: "input", type: "number", step: "0.01", min: "0.5" }); amt.value = p.amount;
    card.append(h("div", { class: "ob-title", text: `Stripe payment link: ${p.description}` }),
      h("div", { class: "mail" }, h("label", { class: "mrow" }, h("span", { text: `Price (${p.currency.toUpperCase()})` }), amt), h("small", { class: "muted", text: `Quantity ${p.quantity}.` + (p.lead_id ? ` For lead #${p.lead_id}.` : "") + " Creates a link in Stripe; no money moves until the customer pays. The agent then sends it to them." })),
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({ amount: amt.value }, "Payment link created ✓") }, icon("card", "sm"), "Approve & create link"), h("button", { class: "btn ghost", onclick: reject }, "Reject"),
        h("span", { class: "sandbox-note" }, icon("shield", "sm"), "Payment links always wait for you")));
  } else if (it.kind === "skill") {
    const TEST = { passed: "Its test passed in the sandbox.", not_run: "Not tested: no sandbox here.", none: "A procedure: no code to test." };
    card.append(h("div", { class: "ob-title", text: it.title }), h("p", { class: "muted small", text: p.description }),
      h("p", { class: "small" }, icon(p.test === "passed" ? "check" : "alert", "sm"), " " + (TEST[p.test] || p.test), ` Files: ${(p.files || []).join(", ")}.`),
      h("details", { class: "pr-diff" }, h("summary", {}, icon("file", "sm"), "SKILL.md"), h("pre", { class: "ob-pre", text: p.skill_md || "" })),
      h("div", { class: "ob-actions" }, h("button", { class: "btn primary", onclick: () => approve({}, "Skill installed ✓") }, icon("sparkles", "sm"), "Approve & install"),
        h("button", { class: "btn ghost", onclick: reject }, "Reject"),
        h("button", { class: "btn ghost", onclick: () => window.apOpen && apOpen("factory") }, "Open in Skill factory")));
  } else {
    card.append(h("div", { class: "ob-title", text: it.title }), h("p", { class: "muted", text: p.summary || "" }),
      h("div", { class: "ob-actions" }, h("button", { class: "btn", onclick: () => approve({}, "Acknowledged") }, icon("check", "sm"), "Acknowledge")));
  }
  return card;
}
function historyRow(it) {
  const [kic] = KIND[it.kind] || ["sparkles"];
  const cls = { sent: "allow", done: "allow", approved: "allow", answered: "allow", rejected: "deny" }[it.status] || "ask";
  return h("details", { class: "hist" }, h("summary", {}, icon(kic, "sm"), h("span", { class: "hist-title", text: it.title }), h("span", { class: "muted", text: agentName(it.agent) }),
    AUTO_TAG(it), h("span", { class: "pilltag " + cls, text: it.status }), h("span", { class: "muted", text: ago(it.decided || it.created) })),
    h("pre", { class: "ob-pre", text: (it.payload.body || it.payload.text || it.payload.question || it.payload.args || it.payload.summary || it.payload.title || "") + (it.result ? "\n\n→ " + it.result : "") }));
}

// ---------------------------------------------------------------- Connections (inside the Company modal)
async function connectionsPane(body) {
  body.replaceChildren(h("div", { class: "typing" }, h("i"), h("i"), h("i")));
  const all = await api("/api/connectors");
  if (all.error) return body.replaceChildren(h("div", { class: "err", text: all.error }));
  body.replaceChildren(h("p", { class: "hint", text: "Connect the tools your company runs on. Tokens are encrypted with your Keychain key, are never shown again, and never reach a model: agents get the tools, not the keys. Anything that writes needs your approval." }),
    h("div", { class: "conns" }, Object.entries(CONN).map(([name, spec]) => connCard(name, spec, all[name], body))));
}
function connCard(name, spec, c, body) {
  const inputs = {};
  const fields = spec.fields.map(([k, label, ph, type]) => {
    let el;
    if (type === "lines") { el = h("textarea", { class: "input", rows: 2, placeholder: ph }); el.value = c[k] || ""; }
    else { el = h("input", { class: "input", type: type === "secret" ? "password" : "text", autocomplete: type === "secret" ? "new-password" : "off", spellcheck: "false",
      placeholder: type === "secret" && c[k + "_set"] ? "Saved. Leave blank to keep it" : ph }); if (type !== "secret") el.value = c[k] || ""; }
    inputs[k] = el;
    return h("div", { class: "field" + (type === "lines" || type === "secret" ? " span2" : "") }, h("label", { text: label }), el);
  });
  const result = h("div", { class: "conn-result" });
  const showCheck = (r) => r ? result.replaceChildren(h("span", { class: "pilltag " + (r.ok ? "allow" : "deny"), text: r.ok ? "Working" : "Problem" }), h("span", { class: "muted small", text: " " + r.detail })) : null;
  showCheck(c.checked);
  const save = async () => {
    const data = {}; for (const k in inputs) data[k] = inputs[k].value;
    const r = await api(`/api/connectors/${name}`, { method: "POST", body: data }); if (r.error) { toast(r.error, true); return null; }
    toast(c.title + " saved"); return r;
  };
  const card = h("details", { class: "conn" + (c.connected ? " on" : ""), open: !c.connected || null },
    h("summary", {}, h("span", { class: "conn-ic" }, icon(spec.icon)), h("div", { class: "conn-name" }, h("b", { text: c.title }), h("small", { text: spec.blurb.split(". ")[0] + "." })),
      h("span", { class: "pilltag " + (c.connected ? (c.checked && !c.checked.ok ? "deny" : "allow") : "muted-pill"), text: c.connected ? (c.checked && !c.checked.ok ? "Check it" : "Connected") : "Not connected" })),
    h("div", { class: "conn-body" }, h("p", { class: "muted small", text: spec.blurb }),
      h("ol", { class: "conn-help" }, spec.help.map(t => h("li", { text: t }))),
      h("div", { class: "grid2" }, fields), spec.extra ? spec.extra(c) : null, result,
      h("div", { class: "modal-actions" },
        c.connected ? h("button", { class: "btn ghost danger", onclick: async () => { if (!confirm(`Disconnect ${c.title}? The saved token is deleted from Argus.`)) return;
          await api(`/api/connectors/${name}`, { method: "DELETE" }); toast(c.title + " disconnected"); connectionsPane(body); } }, "Disconnect") : null,
        h("span", { class: "spacer" }),
        h("button", { class: "btn", onclick: async () => { if (!(await save())) return; result.replaceChildren(h("div", { class: "typing" }, h("i"), h("i"), h("i")));
          showCheck(await api(`/api/connectors/${name}/test`, { method: "POST", body: {} })); } }, "Save & test"),
        h("button", { class: "btn primary", onclick: async () => { if (await save()) connectionsPane(body); } }, "Save"))));
  return card;
}

function diffView(diff) {
  const lines = (diff || "").split("\n"); const shown = lines.slice(0, 3000);
  const cls = (l) => l.startsWith("diff --git") ? "d-head" : l.startsWith("+++") || l.startsWith("---") ? "d-file" : l.startsWith("@@") ? "d-hunk" : l.startsWith("+") ? "d-add" : l.startsWith("-") ? "d-del" : "";
  return h("pre", { class: "ob-pre diff" }, shown.map(l => h("span", { class: cls(l), text: l + "\n" })),
    lines.length > shown.length ? h("span", { class: "d-hunk", text: `… ${lines.length - shown.length} more lines` }) : null);
}

// ---------------------------------------------------------------- Leads view
async function renderLeads(soft) {
  const page = $("page");
  if (soft && page.querySelector("input:focus, select:focus")) return;
  const { leads, statuses } = await api("/api/leads");
  if (T.view !== "leads" || unchanged("leads", [leads, T.leadFilter, T.leadQuery], soft)) return;
  const counts = {}; leads.forEach(l => counts[l.status] = (counts[l.status] || 0) + 1);
  const q = T.leadQuery.toLowerCase();
  const shown = leads.filter(l => (!T.leadFilter || l.status === T.leadFilter) && (!q || [l.name, l.company, l.email, l.website, l.notes].join(" ").toLowerCase().includes(q)));
  const search = h("input", { class: "input", placeholder: "Search leads…", value: T.leadQuery });
  search.oninput = () => { T.leadQuery = search.value; renderLeads().then(() => { const s = $("page").querySelector(".leads-search input"); s.focus(); s.setSelectionRange(s.value.length, s.value.length); }); };
  const funnel = h("div", { class: "funnel" }, h("button", { class: "fstage" + (!T.leadFilter ? " on" : ""), onclick: () => { T.leadFilter = ""; renderLeads(); } }, h("b", { text: leads.length }), "All"),
    statuses.filter(s => s !== "do_not_contact" || counts[s]).map(s => h("button", { class: `fstage s-${s}` + (T.leadFilter === s ? " on" : ""), onclick: () => { T.leadFilter = T.leadFilter === s ? "" : s; renderLeads(); } },
      h("b", { text: counts[s] || 0 }), LEAD_LABEL[s])));
  const table = shown.length ? h("div", { class: "lead-table" }, h("div", { class: "lt-head" }, ["Lead", "Stage", "Fit", "Contact", "Next step", "Updated"].map(t => h("span", { text: t }))),
    shown.map(l => { const bar = h("i"); bar.style.width = (l.score || 0) + "%";
      return h("button", { class: "lt-row", onclick: () => openLead(l, statuses) },
        h("span", { class: "lt-who" }, h("span", { class: "avatar sm", text: (l.name || l.company || "?")[0].toUpperCase() }), h("span", {}, h("b", { text: l.name || l.company }), h("small", { text: l.name ? [l.role, l.company].filter(Boolean).join(" · ") : l.website })),
          l.tainted ? h("span", { class: "dotmark", title: "Found on the web by an agent" }) : null),
        h("span", {}, h("span", { class: `stage s-${l.status}`, text: LEAD_LABEL[l.status] })), h("span", { class: "score" }, h("span", { class: "bar" }, bar), h("small", { text: l.score || "–" })),
        h("span", { class: "lt-contact", text: l.email || (l.handle ? `${l.handle}${l.platform ? " · " + l.platform : ""}` : l.website ? domain(l.website) : "—") }), h("span", { class: "lt-next", text: l.next_step || "—" }), h("span", { class: "muted", text: ago(l.updated) })); }))
    : h("div", { class: "empty" }, icon("target", "lg"), h("b", { text: leads.length ? "No leads match" : "No leads yet" }),
      h("span", { text: leads.length ? "Try another stage or search." : "Your Lead Hunter adds prospects here, and the Inbox Manager adds people who email you. You can add leads too." }),
      leads.length ? null : h("button", { class: "btn primary", onclick: () => { const a = agentById("leadgen"); a ? runNow(a) : null; } }, icon("play", "sm"), "Run the Lead Hunter now"));
  page.replaceChildren(h("div", { class: "page-inner" }, pageHead("Leads", "Your pipeline, from first find to closed deal.",
    h("button", { class: "btn primary", onclick: () => openLead(null, statuses) }, icon("plus", "sm"), "Add lead")), funnel, h("div", { class: "leads-search" }, icon("search", "sm"), search), table));
  if (!T.data) T.data = await api("/api/team");
}
function openLead(l, statuses) {
  modal((box, close) => {
    const fields = ["name", "company", "role", "email", "phone", "website", "source", "handle"]; const inputs = {};
    const PLAT = ["", "web", "reddit", "hn", "x", "facebook", "instagram", "linkedin", "email", "referral", "other"];
    const plat = h("select", { class: "input" }, PLAT.map(v => h("option", { value: v, text: v || "—", selected: (l?.platform || "") === v })));
    const qual = l?.qualification;
    const status = h("select", { class: "input" }, statuses.map(s => h("option", { value: s, text: LEAD_LABEL[s], selected: l && l.status === s })));
    const score = h("input", { class: "input", type: "number", min: 0, max: 100 }); score.value = l ? l.score : 50;
    const next = h("input", { class: "input", placeholder: "e.g. Follow up Thursday if no reply" }); next.value = l?.next_step || "";
    const note = h("textarea", { class: "input", rows: 2, placeholder: l ? "Add a note to the activity log…" : "Why are they a good fit?" });
    box.append(h("h2", { text: l ? (l.name || l.company) : "Add a lead" }), l ? h("p", { class: "sub", text: [l.role, l.company].filter(Boolean).join(" · ") + ` · added by ${agentName(l.owner)} ${ago(l.created)}` }) : h("p", { class: "sub", text: "Agents will research and follow up based on its stage." }),
      h("div", { class: "grid2" }, fields.map(k => { const el = h("input", { class: "input" }); el.value = l?.[k] || ""; inputs[k] = el; return h("div", { class: "field" }, h("label", { text: k[0].toUpperCase() + k.slice(1) }), el); }),
        h("div", { class: "field" }, h("label", { text: "Found on" }), plat),
        h("div", { class: "field" }, h("label", { text: "Stage" }), status), h("div", { class: "field" }, h("label", { text: "Score (0-100)" }), score),
        h("div", { class: "field span2" }, h("label", { text: "Next step" }), next), h("div", { class: "field span2" }, h("label", { text: l ? "Note" : "Notes" }), note)),
      l?.notes ? h("div", { class: "field" }, h("label", { text: "Why they fit" }), h("p", { class: "lead-notes", text: l.notes })) : null,
      qual ? h("div", { class: "qual" }, ["fit", "intent", "budget", "authority", "need", "timing"].filter(k => qual[k] != null).map(k => { const b = h("i"); b.style.width = qual[k] + "%";
        return h("div", { class: "qrow" }, h("span", { text: k[0].toUpperCase() + k.slice(1) }), h("span", { class: "bar" }, b), h("small", { text: qual[k] })); }),
        h("small", { class: "muted", text: `Overall ${qual.overall}/100 · scored ${ago(qual.at)}` })) : null,
      l ? h("div", { class: "timeline" }, h("div", { class: "section-title", text: "Activity" }), [...l.activity].reverse().map(e => h("div", { class: "tl" }, h("span", { class: "tl-dot" }),
        h("div", {}, h("span", { text: e.text }), h("small", { text: `${agentName(e.by)} · ${ago(e.ts)}` }))))) : null,
      h("div", { class: "modal-actions" }, l ? h("button", { class: "btn ghost danger", onclick: async () => { if (!confirm("Delete this lead?")) return; await api(`/api/leads/${l.id}`, { method: "DELETE" }); close(); renderLeads(); } }, icon("trash", "sm"), "Delete") : null,
        h("span", { class: "spacer" }),
        l?.email ? h("button", { class: "btn", onclick: () => { close(); assign(Object.assign({}, agentById("sales"), {})); setTimeout(() => { const ta = document.querySelector(".modal textarea"); if (ta) ta.value = `Write to lead #${l.id} (${l.name || l.company}, ${l.email}): `; }, 50); } }, icon("send", "sm"), "Ask the Closer") : null,
        h("button", { class: "btn primary", onclick: async () => {
          const data = {}; fields.forEach(k => data[k] = inputs[k].value); Object.assign(data, { platform: plat.value, status: status.value, score: +score.value, next_step: next.value, notes: note.value });
          const r = l ? await api(`/api/leads/${l.id}`, { method: "PATCH", body: data }) : await api("/api/leads", { method: "POST", body: data });
          if (r.error) return toast(r.error, true); toast(l ? "Lead updated" : r.created_new === false ? `Already in the CRM as #${r.id}` : "Lead added"); close(); renderLeads();
        } }, l ? "Save" : "Add lead")));
  });
}

// ---------------------------------------------------------------- back from "Sign in with Reddit"
window.afterSignIn = (params) => {
  if (params.get("connect") !== "reddit") return;
  history.replaceState(null, "", "#team");
  if (params.get("error")) toast("Reddit sign-in: " + params.get("error"), true);
  else toast(params.get("ok") ? `Signed in to Reddit as u/${params.get("ok")}` : "Reddit connected");
  setTimeout(() => openCompany("connections"), 300);
};
window.addEventListener("hashchange", () => { const m = location.hash.match(/^#mate\/([a-z0-9_-]{1,40})$/); if (m && T.mate !== m[1]) openMate(m[1]); });
