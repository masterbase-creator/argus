"use strict";
/* Plain names and groups for every tool a teammate can have (the tool picker in Edit teammate / New teammate).
   [label, group, what it does]. Tools not listed fall back to their name, so new tools still show up. */
const TOOL_GROUPS = ["Research", "Browser", "Your knowledge", "Documents", "Code", "Sales and CRM", "Email and calendar",
  "Social", "Money", "Team and goals", "Desktop apps", "Connected apps", "Other"];
const TOOL_LABELS = {
  web_search: ["Web search", "Research", "Search the web"], deep_search: ["Deep research", "Research", "Many searches, read and summarised"],
  news_search: ["News search", "Research"], image_search: ["Image search", "Research"], fetch_url: ["Read a web page", "Research"],
  hn_search: ["Hacker News search", "Research"], check_site: ["Check a website is up", "Research"], check_claims: ["Fact-check claims", "Research", "Checks statements against sources"],
  evidence_for: ["Find evidence", "Research", "Sources for or against a claim"], describe_image: ["Describe an image", "Research"],
  get_datetime: ["Date and time", "Other"],
  browser_open: ["Open a page", "Browser"], browser_read: ["Read the page", "Browser"], browser_snapshot: ["See the page's buttons and fields", "Browser"],
  browser_observe: ["Watch the page change", "Browser"], browser_screenshot: ["Screenshot the page", "Browser"], browser_click: ["Click", "Browser"],
  browser_click_xy: ["Click a spot", "Browser"], browser_type: ["Type into a field", "Browser"], browser_press: ["Press a key", "Browser"],
  browser_select: ["Choose from a list", "Browser"], browser_scroll: ["Scroll", "Browser"], browser_wait: ["Wait for the page", "Browser"],
  browser_back: ["Go back", "Browser"], browser_tabs: ["Switch tabs", "Browser"], browser_session: ["Browser session", "Browser"], browser_close: ["Close the browser", "Browser"],
  recall: ["Recall memories", "Your knowledge"], search_everything: ["Search everything you know", "Your knowledge", "Memory, notes, reports, CRM and the graph, by meaning"],
  search_my_notes: ["Search your notes", "Your knowledge"], get_profile: ["Read your profile", "Your knowledge"],
  graph_search: ["Search the knowledge graph", "Your knowledge"], graph_about: ["Everything about someone or something", "Your knowledge"],
  graph_path: ["How two things connect", "Your knowledge"], graph_remember: ["Add to the knowledge graph", "Your knowledge"],
  read_file: ["Read a file", "Documents"], find_files: ["Find your files", "Documents"], share_file: ["Share a file", "Documents"],
  make_pdf: ["Make a PDF", "Documents"], make_docx: ["Make a Word document", "Documents"], make_xlsx: ["Make a spreadsheet", "Documents"],
  make_pptx: ["Make slides", "Documents"], generate_image: ["Make an image", "Documents"],
  find_report: ["Find a past report", "Team and goals"], read_report: ["Read a past report", "Team and goals"], team_reports: ["Team's recent reports", "Team and goals"],
  run_python: ["Run Python (sandboxed)", "Code"], repo_checkout: ["Get a code repository", "Code"], repo_files: ["List code files", "Code"],
  repo_read: ["Read code", "Code"], repo_search: ["Search code", "Code"], repo_edit: ["Edit code", "Code"], repo_write: ["Write a code file", "Code"],
  repo_run: ["Run tests or commands (sandboxed)", "Code"], propose_pr: ["Propose a pull request", "Code"],
  gh_read: ["Read GitHub", "Code"], gh_issues: ["GitHub issues", "Code"], gh_draft_issue: ["Draft a GitHub issue", "Code"], gh_draft_comment: ["Draft a GitHub comment", "Code"],
  crm_add_lead: ["Add a lead", "Sales and CRM"], crm_find: ["Find leads", "Sales and CRM"], crm_history: ["Lead history", "Sales and CRM"],
  crm_qualify: ["Score a lead", "Sales and CRM"], crm_update_lead: ["Update a lead", "Sales and CRM"], propose_meeting: ["Propose a meeting", "Sales and CRM"],
  check_inbox: ["Check the inbox", "Email and calendar"], read_email: ["Read an email", "Email and calendar"], draft_email: ["Draft an email", "Email and calendar"],
  calendar_agenda: ["Your calendar", "Email and calendar"], briefing: ["Daily briefing", "Email and calendar"], meeting_prep: ["Meeting prep", "Email and calendar"],
  draft_post: ["Draft a post", "Social"], reddit_search: ["Search Reddit", "Social"], reddit_read: ["Read a Reddit thread", "Social"],
  reddit_watch: ["Watch Reddit", "Social"], reddit_draft_reply: ["Draft a Reddit reply", "Social"],
  x_search: ["Search X", "Social"], x_find: ["Find people on X", "Social"], x_mentions: ["Your X mentions", "Social"], x_dms: ["Your X messages", "Social"],
  x_draft_post: ["Draft an X post", "Social"], x_draft_dm: ["Draft an X message", "Social"],
  fb_overview: ["Facebook page overview", "Social"], fb_comments: ["Facebook comments", "Social"], fb_messages: ["Facebook messages", "Social"],
  ig_comments: ["Instagram comments", "Social"], meta_draft: ["Draft a Facebook/Instagram reply", "Social"],
  slack_read: ["Read Slack", "Social"], slack_draft: ["Draft a Slack message", "Social"],
  stripe_summary: ["Revenue summary (Stripe)", "Money"], stripe_invoices: ["Invoices (Stripe)", "Money"], stripe_payment_link: ["Payment link (Stripe)", "Money"],
  ask_owner: ["Ask you a question", "Team and goals"], delegate: ["Hand work to a teammate", "Team and goals"], start_goal: ["Start a goal", "Team and goals"],
  goal_status: ["Goal progress", "Team and goals"], watch_create: ["Set up a watch", "Team and goals"], watch_alerts: ["Watch alerts", "Team and goals"],
  use_skill: ["Use a skill", "Other"], read_skill_file: ["Read a skill's file", "Other"], draft_skill: ["Draft a new skill", "Other"],
  desktop_apps: ["List open apps", "Desktop apps"], desktop_read: ["Read an app's window", "Desktop apps"], desktop_screenshot: ["Screenshot an app", "Desktop apps"],
  desktop_click: ["Click in an app", "Desktop apps"], desktop_type: ["Type in an app", "Desktop apps"], desktop_key: ["Press keys in an app", "Desktop apps"],
  desktop_menu: ["Use an app's menu", "Desktop apps"], desktop_open: ["Open an app", "Desktop apps"],
};
/* Tools from connected apps (MCP servers) are named mcp__<app>__<tool>: show "app: tool". */
const mcpParts = (t) => { const m = /^mcp__(.+?)__(.+)$/.exec(t); return m ? [m[1], m[2]] : null; };
function toolLabel(t) { const m = mcpParts(t); if (m) return `${m[0]}: ${m[1].replace(/_/g, " ")}`; return (TOOL_LABELS[t] || [t.replace(/_/g, " ")])[0]; }
function toolGroup(t) { if (mcpParts(t)) return "Connected apps"; return (TOOL_LABELS[t] || [])[1] || "Other"; }
/* A grouped picker. Returns { el, selected: Set }. */
function toolPicker(all, chosen) {
  const sel = new Set(chosen);
  const groups = TOOL_GROUPS.map(g => [g, all.filter(t => toolGroup(t) === g)]).filter(([, ts]) => ts.length);
  const el = h("div", { class: "tool-picker" }, ...groups.map(([g, ts]) => {
    const all_on = () => ts.every(t => sel.has(t));
    const head = h("button", { class: "tool-group-t", title: "Select or clear this group" }, g, h("small", { class: "muted", text: ` ${ts.length}` }));
    const chips = ts.map(t => {
      const L = TOOL_LABELS[t];
      const b = h("button", { class: "chip" + (sel.has(t) ? " on" : ""), title: (L && L[2] ? L[2] + " · " : "") + t }, icon(toolInfo(t)[0], "sm"), toolLabel(t));
      b.onclick = () => { sel.has(t) ? sel.delete(t) : sel.add(t); b.classList.toggle("on", sel.has(t)); }; return b;
    });
    head.onclick = () => { const on = !all_on(); ts.forEach((t, i) => { on ? sel.add(t) : sel.delete(t); chips[i].classList.toggle("on", on); }); };
    return h("div", { class: "tool-group" }, head, h("div", { class: "tool-chips" }, ...chips));
  }));
  return { el, selected: sel };
}
window.toolPicker = toolPicker; window.toolLabel = toolLabel;
