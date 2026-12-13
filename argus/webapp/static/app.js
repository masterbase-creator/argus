"use strict";
/* Argus web app. No framework, no build step. Model output is rendered with marked + DOMPurify only. */

// ---------------------------------------------------------------- icons (paths from Lucide, ISC licence)
const ICONS = {
  back: '<path d="m15 18-6-6 6-6"/>',
  download: '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>',
  brain: '<path d="M9.5 2A2.5 2.5 0 0 0 7 4.5v.2A3 3 0 0 0 4.5 9a3 3 0 0 0 .5 5.6V15a3 3 0 0 0 4.5 2.6A2.5 2.5 0 0 0 12 19.5V4.5A2.5 2.5 0 0 0 9.5 2Z"/><path d="M14.5 2A2.5 2.5 0 0 1 17 4.5v.2A3 3 0 0 1 19.5 9a3 3 0 0 1-.5 5.6V15a3 3 0 0 1-4.5 2.6A2.5 2.5 0 0 1 12 19.5"/>',
  monitor: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
  kanban: '<rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="10" y="4" width="5" height="10" rx="1.5"/><rect x="17" y="4" width="4" height="13" rx="1.5"/>',
  git: '<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="8" r="2.5"/><path d="M6 8.5v7"/><path d="M18 10.5c0 4-6 3-11 6"/>',
  hash: '<path d="M4 9h16M4 15h16M10 3 8 21M16 3l-2 18"/>',
  calendar: '<rect x="3" y="4.5" width="18" height="16" rx="2.5"/><path d="M3 9.5h18M8 2.5v4M16 2.5v4"/>',
  card: '<rect x="2.5" y="5" width="19" height="14" rx="2.5"/><path d="M2.5 10h19M6.5 15h4"/>',
  plug: '<path d="M9 2v5M15 2v5"/><path d="M6 7h12v4a6 6 0 0 1-12 0z"/><path d="M12 17v5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
  arrowUp: '<path d="m5 12 7-7 7 7"/><path d="M12 19V5"/>', stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  paperclip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
  shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
  moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>', x: '<path d="M18 6 6 18M6 6l12 12"/>',
  panel: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>',
  copy: '<rect x="8" y="8" width="14" height="14" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
  check: '<path d="M20 6 9 17l-5-5"/>', chevron: '<path d="m6 9 6 6 6-6"/>',
  thumb: '<path d="M7 10v12"/><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z"/>',
  globe: '<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/>',
  terminal: '<path d="m4 17 6-6-6-6"/><path d="M12 19h8"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>',
  sparkles: '<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/>',
  book: '<path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/>',
  bookmark: '<path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/>',
  trash: '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2"/>',
  user: '<circle cx="12" cy="8" r="5"/><path d="M20 21a8 8 0 0 0-16 0"/>', clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  layers: '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/><path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>',
  bulb: '<path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5"/><path d="M9 18h6"/><path d="M10 22h4"/>',
  key: '<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/>',
  cpu: '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/>',
  alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  lock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  message: '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>',
  users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
  inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
  target: '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
  crown: '<path d="M11.56 3.27a.5.5 0 0 1 .88 0l2.95 5.6a1 1 0 0 0 1.52.3l4.27-3.67a.5.5 0 0 1 .8.52l-2.83 10.25a1 1 0 0 1-.96.73H5.81a1 1 0 0 1-.96-.73L2.02 6.02a.5.5 0 0 1 .8-.52l4.27 3.67a1 1 0 0 0 1.52-.3z"/><path d="M5 21h14"/>',
  handshake: '<rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/>',
  megaphone: '<path d="m3 11 18-5v12L3 14v-3z"/><path d="M11.6 16.8a3 3 0 1 1-5.8-1.6"/>',
  microscope: '<path d="M10 2v7.31"/><path d="M14 9.3V1.99"/><path d="M8.5 2h7"/><path d="M14 9.3a6.5 6.5 0 1 1-4 0"/><path d="M5.52 16h12.96"/>',
  wallet: '<path d="M19 7V4a1 1 0 0 0-1-1H5a2 2 0 0 0 0 4h15a1 1 0 0 1 1 1v4h-3a2 2 0 0 0 0 4h3a1 1 0 0 0 1-1v-2a1 1 0 0 0-1-1"/><path d="M3 5v14a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1v-4"/>',
  clipboard: '<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="m9 14 2 2 4-4"/>',
  lifebuoy: '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="4"/><path d="m4.93 4.93 4.24 4.24M14.83 9.17l4.24-4.24M14.83 14.83l4.24 4.24M9.17 14.83l-4.24 4.24"/>',
  code: '<path d="m16 18 6-6-6-6"/><path d="m8 6-6 6 6 6"/>',
  server: '<rect x="2" y="2" width="20" height="8" rx="2"/><rect x="2" y="14" width="20" height="8" rx="2"/><path d="M6 6h.01M6 18h.01"/>',
  gauge: '<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>',
  play: '<path d="M7 4.5v15l12-7.5z"/>', power: '<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.77.04"/>',
  sliders: '<path d="M20 7h-9M14 17H5"/><circle cx="17" cy="17" r="3"/><circle cx="7" cy="7" r="3"/>',
  building: '<rect x="4" y="2" width="16" height="20" rx="2"/><path d="M9 22v-4h6v4M8 6h.01M16 6h.01M12 6h.01M12 10h.01M12 14h.01M16 10h.01M16 14h.01M8 10h.01M8 14h.01"/>',
  mail: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/>',
  edit: '<path d="M21.17 6.81a2.83 2.83 0 0 0-4-4L3.84 16.17a2 2 0 0 0-.5.83l-1.32 4.35a.5.5 0 0 0 .62.62l4.35-1.32a2 2 0 0 0 .83-.5z"/>',
  send: '<path d="M14.54 21.69a.5.5 0 0 0 .94-.03l6.5-19a.5.5 0 0 0-.64-.64l-19 6.5a.5.5 0 0 0-.03.94l7.93 3.18a2 2 0 0 1 1.11 1.11z"/><path d="m21.85 2.15-10.94 10.94"/>',
  activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>', help: '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
  radar: '<path d="M19.07 4.93A10 10 0 0 0 6.99 3.34"/><path d="M4 6h.01"/><path d="M2.29 9.62A10 10 0 1 0 21.31 8.35"/><path d="M16.24 7.76A6 6 0 1 0 8.23 16.67"/><path d="M12 18h.01"/><path d="M17.99 11.66A6 6 0 0 1 15.77 16.67"/><circle cx="12" cy="12" r="2"/><path d="m13.41 10.59 5.66-5.66"/>',
  share: '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="m8.59 13.51 6.83 3.98M15.41 6.51l-6.82 3.98"/>',
  chart: '<path d="M3 3v16a2 2 0 0 0 2 2h16"/><path d="M18 17V9M13 17V5M8 17v-3"/>',
  file: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>',
  pause: '<rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>',
  x2: '<path d="M4 4l16 16M20 4 4 20"/>', news: '<path d="M4 22h16a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v16a2 2 0 0 1-2 2Zm0 0a2 2 0 0 1-2-2v-9c0-1.1.9-2 2-2h2"/><path d="M18 14h-8M15 18h-5M10 6h8v4h-8z"/>',
};
function icon(name, size) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "i" + (size ? " " + size : ""));
  s.innerHTML = ICONS[name] || ""; return s;
}
document.querySelectorAll("[data-icon]").forEach(el => el.prepend(icon(el.dataset.icon, el.dataset.size)));

// ---------------------------------------------------------------- helpers
const $ = (id) => document.getElementById(id);
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v; else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "text") el.textContent = v; else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return el;
}
async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: { "X-Argus": "1" }, credentials: "same-origin" };
  if (opts.body instanceof FormData) init.body = opts.body;
  else if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, init);
  if (r.status === 401) { location.href = "/login"; throw new Error("signed out"); }
  if (opts.raw) return r;
  const data = await r.json().catch(() => ({}));
  if (!r.ok && !data.error) data.error = `Request failed (${r.status})`;
  return data;
}
function toast(msg, bad) {
  const t = h("div", { class: "toast" + (bad ? " bad" : ""), text: msg }); $("toasts").append(t);
  setTimeout(() => t.remove(), 3200);
}
const domain = (u) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch (_) { return u; } };
const store = { get(k, d) { try { return JSON.parse(localStorage.getItem("argus-" + k)) ?? d; } catch (_) { return d; } },
                set(k, v) { try { localStorage.setItem("argus-" + k, JSON.stringify(v)); } catch (_) {} } };

// ---------------------------------------------------------------- markdown (sanitised)
let mdReady = false;
function setupMarkdown() {
  if (mdReady || !window.marked || !window.DOMPurify) return;
  marked.setOptions({ gfm: true, breaks: false });
  DOMPurify.addHook("afterSanitizeAttributes", (n) => {
    if (n.tagName === "A") { n.setAttribute("target", "_blank"); n.setAttribute("rel", "noopener noreferrer nofollow"); }
    if (n.tagName === "IMG") {  // only Argus-generated images; anything else could be a tracking/exfil beacon
      const src = n.getAttribute("src") || "";
      if (!src.startsWith("/api/images/")) n.remove();
    }
  });
  mdReady = true;
}
function renderMd(el, text) {
  setupMarkdown();
  if (!mdReady) { el.textContent = text; return; }
  el.innerHTML = DOMPurify.sanitize(marked.parse(text || ""), {
    FORBID_TAGS: ["style", "iframe", "form", "input", "button", "textarea", "select", "object", "embed", "svg", "math"],
    FORBID_ATTR: ["style"] });
  el.querySelectorAll("pre > code").forEach((code) => {
    const pre = code.parentElement; const lang = (code.className.match(/language-([\w+-]+)/) || [])[1] || "code";
    if (window.hljs) { try { hljs.highlightElement(code); } catch (_) {} }
    const btn = h("button", { onclick: () => { navigator.clipboard.writeText(code.textContent); btn.lastChild.textContent = "Copied"; setTimeout(() => btn.lastChild.textContent = "Copy", 1500); } }, icon("copy", "sm"), h("span", { text: "Copy" }));
    pre.prepend(h("div", { class: "code-head" }, h("span", { text: lang }), btn));
  });
}
function splitThink(text) {  // some local models put reasoning in <think> tags
  const m = text.match(/<think>([\s\S]*?)(<\/think>|$)/);
  if (!m) return { think: "", answer: text };
  return { think: m[1].trim(), answer: text.replace(m[0], "").trim() };
}

// ---------------------------------------------------------------- tools vocabulary
const TOOLS = {
  web_search: ["globe", "Searched the web", "Searching the web"], news_search: ["news", "Checked the news", "Checking the news"],
  x_search: ["x2", "Searched X", "Searching X"], image_search: ["image", "Found images", "Finding images"],
  fetch_url: ["book", "Read a page", "Reading a page"], read_file: ["book", "Read a file", "Reading a file"],
  deep_search: ["layers", "DeepSearch", "Researching deeply"], run_python: ["terminal", "Ran Python", "Running Python"],
  run_shell: ["terminal", "Ran a command", "Running a command"], generate_image: ["image", "Created an image", "Creating an image"],
  describe_image: ["image", "Looked at an image", "Looking at an image"], remember: ["bookmark", "Saved to memory", "Saving to memory"],
  recall: ["bookmark", "Checked memory", "Checking memory"], forget: ["bookmark", "Forgot a memory", "Forgetting"],
  get_profile: ["user", "Checked your profile", "Checking your profile"], update_profile: ["user", "Updated your profile", "Updating your profile"],
  search_my_notes: ["book", "Searched your notes", "Searching your notes"], get_datetime: ["clock", "Checked the time", "Checking the time"],
  crm_add_lead: ["target", "Added a lead", "Adding a lead"], crm_update_lead: ["target", "Updated a lead", "Updating a lead"],
  crm_find: ["target", "Checked the CRM", "Checking the CRM"], check_inbox: ["inbox", "Checked the inbox", "Checking the inbox"],
  read_email: ["mail", "Read an email", "Reading an email"], draft_email: ["mail", "Drafted an email", "Drafting an email"],
  draft_post: ["megaphone", "Drafted a post", "Drafting a post"], ask_owner: ["help", "Asked you a question", "Asking you"],
  delegate: ["users", "Handed off a task", "Handing off a task"],
  use_skill: ["sparkles", "Used a skill", "Loading a skill"], read_skill_file: ["sparkles", "Read a skill file", "Reading a skill file"],
  share_file: ["file", "Shared a file", "Sharing a file"], make_docx: ["file", "Made a Word document", "Making a Word document"],
  make_xlsx: ["file", "Made a spreadsheet", "Making a spreadsheet"], make_pptx: ["file", "Made a slide deck", "Making a slide deck"], team_reports: ["activity", "Read team reports", "Reading team reports"],
  check_site: ["server", "Checked a site", "Checking a site"],
  gh_issues: ["git", "Checked GitHub", "Checking GitHub"], gh_read: ["git", "Read an issue", "Reading an issue"],
  gh_draft_issue: ["git", "Drafted an issue", "Drafting an issue"], gh_draft_comment: ["git", "Drafted a comment", "Drafting a comment"],
  repo_checkout: ["git", "Cloned the repo", "Cloning the repo"], repo_files: ["code", "Listed files", "Listing files"],
  repo_read: ["code", "Read code", "Reading code"], repo_search: ["search", "Searched the code", "Searching the code"],
  repo_edit: ["edit", "Edited code", "Editing code"], repo_write: ["edit", "Wrote a file", "Writing a file"],
  repo_run: ["terminal", "Ran tests in the sandbox", "Running tests"], propose_pr: ["git", "Proposed a pull request", "Preparing a pull request"],
  stripe_summary: ["card", "Checked Stripe", "Checking Stripe"], stripe_invoices: ["card", "Checked invoices", "Checking invoices"],
  slack_read: ["hash", "Read Slack", "Reading Slack"], slack_draft: ["hash", "Drafted a Slack message", "Drafting a Slack message"],
  calendar_agenda: ["calendar", "Checked the calendar", "Checking the calendar"], propose_meeting: ["calendar", "Proposed a meeting", "Proposing a meeting"],
  make_pdf: ["file", "Made a PDF", "Making a PDF"], find_report: ["search", "Searched old reports", "Searching old reports"],
  read_report: ["activity", "Read an old report", "Reading an old report"], find_files: ["file", "Found documents", "Finding documents"],
  reddit_watch: ["radar", "Checked the Reddit watch list", "Checking Reddit"], reddit_search: ["radar", "Searched Reddit", "Searching Reddit"],
  reddit_read: ["radar", "Read a Reddit thread", "Reading Reddit"], reddit_draft_reply: ["radar", "Drafted a Reddit reply", "Drafting a Reddit reply"],
  hn_search: ["news", "Searched Hacker News", "Searching Hacker News"], x_find: ["x2", "Searched X", "Searching X"],
  x_mentions: ["x2", "Checked X mentions", "Checking X mentions"], x_dms: ["x2", "Checked X messages", "Checking X messages"],
  x_draft_post: ["x2", "Drafted an X post", "Drafting an X post"], x_draft_dm: ["x2", "Drafted an X message", "Drafting an X message"],
  fb_overview: ["share", "Checked the Facebook Page", "Checking Facebook"], fb_comments: ["share", "Read Facebook comments", "Reading Facebook comments"],
  fb_messages: ["share", "Read Messenger", "Reading Messenger"], ig_comments: ["share", "Read Instagram comments", "Reading Instagram"],
  meta_draft: ["share", "Drafted a Facebook/Instagram reply", "Drafting for Facebook/Instagram"],
  crm_qualify: ["gauge", "Scored a lead", "Scoring a lead"], crm_history: ["target", "Read a lead's history", "Reading a lead's history"],
  stripe_payment_link: ["card", "Prepared a payment link", "Preparing a payment link"],
  browser_open: ["globe", "Opened a page in the browser", "Opening a page"], browser_snapshot: ["globe", "Looked at the page", "Looking at the page"],
  browser_read: ["book", "Read the page", "Reading the page"], browser_click: ["globe", "Clicked", "Clicking"],
  browser_click_xy: ["globe", "Clicked", "Clicking"], browser_type: ["edit", "Typed", "Typing"],
  browser_select: ["globe", "Chose an option", "Choosing an option"], browser_press: ["globe", "Pressed a key", "Pressing a key"],
  browser_scroll: ["globe", "Scrolled", "Scrolling"], browser_back: ["globe", "Went back", "Going back"],
  browser_wait: ["clock", "Waited for the page", "Waiting for the page"], browser_tabs: ["layers", "Checked the tabs", "Checking tabs"],
  browser_screenshot: ["image", "Took a screenshot", "Taking a screenshot"], browser_close: ["globe", "Closed the browser", "Closing the browser"],
  graph_search: ["share", "Searched your graph", "Searching your graph"], graph_about: ["share", "Looked up your graph", "Looking it up in your graph"],
  graph_path: ["share", "Traced a connection", "Tracing a connection"], graph_remember: ["share", "Added to your graph", "Adding to your graph"],
  start_goal: ["target", "Started a goal", "Starting a goal"], goal_status: ["target", "Checked the goals", "Checking the goals"],
  watch_create: ["radar", "Set a watch", "Setting a watch"], watch_alerts: ["radar", "Read the alerts", "Reading the alerts"],
  evidence_for: ["shield", "Looked at the evidence", "Looking at the evidence"], check_claims: ["shield", "Checked the claims", "Checking the claims"],
  draft_skill: ["sparkles", "Drafted a skill", "Drafting a skill"],
};
function niceTool(n) {  // "send_email" -> "Send email"; "mcp__notion__search_pages" -> "Notion: search pages"
  const m = /^mcp__([a-z0-9-]+?)__(.+)$/.exec(n || ""); const words = (x) => x.replace(/[_-]+/g, " ").trim();
  const cap = (x) => x.charAt(0).toUpperCase() + x.slice(1);
  return m ? `${cap(words(m[1]))}: ${words(m[2])}` : cap(words(n || "")) || "Used a tool";
}
const toolInfo = (n) => TOOLS[n] || ["sparkles", niceTool(n), niceTool(n)];
const VERB = { run_python: "run Python code", run_shell: "run a shell command", remember: "save this to your memory",
  forget: "delete a memory", update_profile: "update your profile", generate_image: "create an image (sends the prompt to your image provider)",
  fetch_url: "open a web page", read_file: "read a file", describe_image: "look at an image" };
function argSummary(args) {
  try { const o = JSON.parse(args); if (!o || typeof o !== "object") return ""; const v = o.query || o.url || o.path || o.question || o.prompt || o.fact || o.code || o.text || o.key || o.option
          || (o.ref != null ? "element [" + o.ref + "]" : null) || Object.values(o)[0];
        return v == null ? "" : String(v).split("\n")[0].slice(0, 140); } catch (_) { return String(args || "").slice(0, 140); }
}

// ---------------------------------------------------------------- state
const S = { purpose: null, state: null, conv: null, convs: [], streaming: false, files: [], think: false, deep: false, persona: "witty", brain: null, ctrl: null };

async function loadState() {
  S.state = await api("/api/state");
  $("quitBtn").classList.toggle("hidden", !S.state.desktop);
  S.brain = S.state.brain; S.persona = S.state.persona || "witty";
  renderBrain(); renderPersona(); renderMe(); if (!S.purpose) renderWelcome(); window.renderNav?.();
  const sb = S.state.sandbox;
  $("sandboxLabel").textContent = sb === "docker" ? "Sandboxed · Docker" : sb === "none" ? "No sandbox" : "Sandboxed · " + sb;
  $("securityBtn").classList.toggle("weak", sb !== "docker");
}

// ---------------------------------------------------------------- brain & persona menus
function brainLabel(v) {
  for (const g of (S.state && S.state.providers) || []) { const r = g.models.find(r => r.value === v); if (r) return r.label; }
  if (v === "claude-code") return "Claude";
  const name = String(v || "").split("/").pop(); return S.moreLabels?.[v] || name;
}
function renderBrain() {
  const eff = S.state && S.state.effort ? (EFFORTS.find(e => e[0] === S.state.effort) || [0, S.state.effort])[1] : "";
  $("brainLabel").textContent = S.brain ? brainLabel(S.brain) + (eff ? ` · ${eff}` : "") : "Choose a brain";
  $("brainDot").className = "dot " + (S.brain ? "on" : "off");
}
function openMenu(menu, build) {
  const wasOpen = !menu.classList.contains("hidden"); closeMenus(); if (wasOpen) return;
  menu.replaceChildren(...build()); menu.classList.remove("hidden");
}
function closeMenus() { document.querySelectorAll(".menu").forEach(m => m.classList.add("hidden")); }
document.addEventListener("click", (e) => { if (!e.target.closest(".dropdown")) closeMenus(); });
// Brains can be connected outside this page (e.g. `claude auth login` in a terminal), so refresh before opening.
$("brainBtn").onclick = async () => {
  if ($("brainMenu").classList.contains("hidden")) {
    try { const s = await api("/api/state"); S.state.brains = s.brains; if (!s.brain_chosen) S.brain = s.brain; renderBrain(); } catch (_) {}
  }
  openBrainMenu();
};
const EFFORTS = [["", "Auto", "The model decides"], ["low", "Low", "Fastest answers"], ["medium", "Medium", "Balanced"],
  ["high", "High", "Thinks harder"], ["xhigh", "Extra high", "Claude only; others use High"], ["max", "Max", "Deepest and slowest; Claude only"]];
const PROVIDER_ICON = { claude: "sparkles", chatgpt: "globe", local: "cpu" };
const openBrainMenu = () => openMenu($("brainMenu"), () => {
  const items = []; const groups = S.state.providers || [];
  for (const g of groups) {
    items.push(h("div", { class: "menu-label provider-head" }, icon(PROVIDER_ICON[g.id] || "key", "sm"), h("span", { text: g.name }),
      g.region ? h("span", { class: "region", text: g.region }) : null, h("small", { text: g.detail || "" })));
    for (const r of g.models) items.push(h("button", { class: "menu-item model-row" + (r.value === S.brain ? " selected" : ""), onclick: () => setBrain(r.value) },
      h("span", { class: "model-name", text: r.label }),
      r.note ? h("span", { class: "model-note" }, icon("help", "sm"), r.note) : null,
      h("span", { class: "check" }, r.value === S.brain ? icon("check", "sm") : null)));
    if (g.more) items.push(h("button", { class: "menu-item more-row", onclick: (e) => { e.stopPropagation(); closeMenus(); openMoreModels(g); } },
      h("span", { text: `More ${g.name} models` }), h("small", { text: String(g.more) }), icon("chevron", "sm")));
  }
  if (!groups.length) items.push(h("div", { class: "menu-item", text: "Nothing connected yet" }));
  const cur = EFFORTS.find(e => e[0] === (S.state.effort || "")) || EFFORTS[0];
  const effortList = h("div", { class: "effort-list hidden" }, ...EFFORTS.map(([v, name, desc]) => h("button", {
    class: "menu-item" + (v === cur[0] ? " selected" : ""), onclick: async (ev) => { ev.stopPropagation(); S.state.effort = v;
      await sharedPref({ effort: v }); renderBrain(); closeMenus(); toast("Effort: " + name); } },
    h("span", {}, name, h("small", { text: desc })), v === cur[0] ? h("span", { class: "check" }, icon("check", "sm")) : null)));
  items.push(h("div", { class: "menu-sep" }),
    h("button", { class: "menu-item effort-toggle", onclick: (e) => { e.stopPropagation(); effortList.classList.toggle("hidden"); e.currentTarget.classList.toggle("open"); } },
      h("span", { class: "model-name", text: "Effort" }), h("small", { class: "effort-cur", text: cur[1] }), icon("chevron", "sm")), effortList,
    h("div", { class: "menu-sep" }), h("button", { class: "menu-item", onclick: () => { closeMenus(); openOnboarding(); } }, icon("plus", "sm"), "Connect another AI"));
  return items;
});
async function openMoreModels(g) {
  const d = await api(`/api/models/${encodeURIComponent(g.id)}`); const all = d.models || [];
  modal((box, close) => {
    const q = h("input", { class: "input", placeholder: `Search ${all.length} ${g.name} models`, autocomplete: "off" });
    const list = h("div", { class: "more-list" });
    const draw = () => { const s = q.value.trim().toLowerCase();
      const rows = all.filter(r => !s || r.label.toLowerCase().includes(s) || r.value.toLowerCase().includes(s));
      list.replaceChildren(...rows.map(r => h("button", { class: "menu-item model-row" + (r.value === S.brain ? " selected" : ""),
        onclick: async () => { S.moreLabels = { ...(S.moreLabels || {}), [r.value]: r.label }; await setBrain(r.value); close(); } },
        h("span", {}, r.label, h("small", { text: r.value })), r.value === S.brain ? h("span", { class: "check" }, icon("check", "sm")) : null)),
        rows.length ? null : h("p", { class: "hint", text: "No model matches." })); };
    q.oninput = draw; draw();
    box.append(h("h2", { text: `${g.name} models` }),
      h("p", { class: "sub", text: "Every model Argus knows for this provider, newest first. Names come from LiteLLM's model list." }), q, list);
    setTimeout(() => q.focus(), 50);
  });
}
// Brain, persona and effort are the owner's saved choices; someone else's pick lasts for their own visit only.
const sharedPref = (body) => ["owner", "admin"].includes((S.state?.me || { role: "owner" }).role) ? api("/api/prefs", { method: "POST", body }) : null;
async function setBrain(v) { S.brain = v; closeMenus(); renderBrain(); await sharedPref({ brain: v }); toast("Brain: " + brainLabel(v)); }
function renderPersona() { $("personaLabel").textContent = S.persona; }
const PERSONA_DESC = { witty: "Direct, curious, a little funny", fun: "Playful and irreverent", regular: "Neutral and concise",
  researcher: "Evidence first, always sourced", coder: "Senior engineer mode", teacher: "Step by step tutor" };
$("personaBtn").onclick = () => openMenu($("personaMenu"), () => S.state.personas.map(p =>
  h("button", { class: "menu-item", onclick: async () => { S.persona = p; renderPersona(); closeMenus(); await sharedPref({ persona: p }); } },
    h("span", {}, p, h("small", { text: PERSONA_DESC[p] || "Custom persona" })), p === S.persona ? h("span", { class: "check" }, icon("check", "sm")) : null)));

// ---------------------------------------------------------------- welcome
const ROLE_LABEL = { owner: "Owner", admin: "Admin", member: "Member", viewer: "Viewer" };
function renderMe() {
  const me = S.state.me || { role: "owner" }, owner = me.role === "owner";
  document.body.dataset.role = me.role;
  for (const id of ["meProfile", "meMemory", "meSecurity"]) $(id)?.classList.toggle("hidden", !owner);
  $("meSub").textContent = owner ? "Account and settings" : `${ROLE_LABEL[me.role] || me.role} · account`;
  document.querySelector(".me-menu-head small").textContent = owner ? "Your Argus, on this computer" : `${ROLE_LABEL[me.role] || me.role} on this Argus`;
  const name = S.state.profile.name || "";
  $("meName").textContent = $("meName2").textContent = name || "You"; $("meAvatar2").textContent = $("meAvatar").textContent = $("drawerAvatar").textContent = (name || "A")[0].toUpperCase();
  $("drawerTitle").textContent = name || "You";
  $("memCount").textContent = S.state.memory_count; $("kbCount").textContent = S.state.kb_count;
}
function renderWelcome() {
  const hr = new Date().getHours(), name = (S.state.profile.name || "").split(" ")[0];
  const part = hr < 5 ? "Up late" : hr < 12 ? "Good morning" : hr < 18 ? "Good afternoon" : "Good evening";
  $("greeting").replaceChildren(...[part + (name ? ", " : ""), name ? h("span", { class: "grad", text: name }) : null].filter(Boolean));
  const interests = (S.state.profile.interests || "").split(/[,;]/).map(s => s.trim()).filter(Boolean);
  const sug = [
    ["news", "What's happening today", interests.length ? `in ${interests.slice(0, 2).join(" & ")}` : "Top stories with sources",
      interests.length ? `What's the most important news today about ${interests.slice(0, 3).join(", ")}? Use sources.` : "What are the biggest news stories today? Cite sources."],
    ["layers", "DeepSearch", "A researched answer with citations", "__deep__What's the current state of fusion energy, and who's closest to commercial power?"],
    ["x2", "What's X saying", "Real-time public reaction", "What are people on X saying about AI this week?"],
    ["user", S.state.profile.name ? "What do you know about me?" : "Get to know me", S.state.profile.name ? "Your profile and memories" : "Set up your profile in a minute",
      S.state.profile.name ? "What do you know about me so far? Check my profile and memories." : "Ask me 5 quick questions to get to know me, and save my answers to my profile."],
];
  const guest = (S.state.me || { role: "owner" }).role !== "owner";
  if (guest) sug[3] = ["users", "Ask the team", "Give a teammate a job", "What is the team working on right now, and what's waiting for approval?"];
  $("welcomeSub").textContent = guest ? "Ask anything. I search the web and X in real time, and work with the team's CRM, Drive, goals and teammates. Your chats are private to you."
    : "Ask anything. I search the web and X in real time, read your files, and remember what matters to you.";
  $("suggestions").replaceChildren(...sug.map(([ic, t, sub, prompt]) => h("button", { class: "suggestion", onclick: () => {
    if (prompt.startsWith("__deep__")) { setDeep(true); prompt = prompt.slice(8); } $("input").value = prompt; autosize(); send(); } },
    icon(ic), h("div", {}, h("b", { text: t }), h("span", { text: sub })))));
}
function showWelcome(on) { $("welcome").classList.toggle("hidden", !on); }

// ---------------------------------------------------------------- conversations list
async function loadConvs() { S.convs = await api("/api/conversations"); renderConvs(); }
function renderConvs() {
  const q = $("searchInput").value.trim().toLowerCase(); const list = $("convList"); list.replaceChildren();
  const items = S.convs.filter(c => !q || c.title.toLowerCase().includes(q));
  if (!items.length) { list.append(h("div", { class: "conv-empty", text: q ? "No matching chats." : "Your chats will appear here." })); return; }
  const now = new Date(); const day = 864e5; let last = "";
  for (const c of items) {
    const d = new Date(c.updated); const age = (now - d) / day;
    const g = d.toDateString() === now.toDateString() ? "Today" : age < 2 ? "Yesterday" : age < 7 ? "Previous 7 days" : age < 30 ? "Previous 30 days" : "Older";
    if (g !== last) { list.append(h("div", { class: "conv-group", text: g })); last = g; }
    list.append(h("button", { class: "conv" + (S.conv === c.id ? " active" : ""), onclick: () => openConv(c.id), title: c.title },
      h("span", { text: c.title }),
      h("i", { class: "del", title: "Delete", onclick: async (e) => { e.stopPropagation(); if (!confirm("Delete this chat?")) return;
        await api(`/api/conversations/${c.id}`, { method: "DELETE" }); if (S.conv === c.id) newChat(); loadConvs(); } }, icon("trash", "sm"))));
  }
}
$("searchInput").oninput = renderConvs;

async function openConv(id) {
  if (S.streaming) return;
  const c = await api(`/api/conversations/${id}`);
  if (c.error) { toast("Chat not found", true); return newChat(); }
  window.showView?.("chat", true); S.conv = id; S.purpose = c.purpose || null; history.replaceState(null, "", "#c/" + id); showWelcome(false);
  $("thread").replaceChildren(); for (const t of c.display) $("thread").append(t.role === "user" ? userMsg(t) : assistantMsg(t).el);
  renderConvs(); scrollDown(true); closeSide();
}
function newChat() {
  if (S.streaming) stopRun();
  window.showView?.("chat", true); S.conv = null; S.purpose = null; history.replaceState(null, "", "#"); $("thread").replaceChildren();
  $("input").placeholder = "Ask Argus anything…"; if (S.state) renderWelcome(); window.markNav?.("chat");
  showWelcome(true); renderConvs(); $("input").focus(); closeSide();
}
$("newChatBtn").onclick = newChat;

// ---------------------------------------------------------------- messages
function userMsg(t) {
  return h("div", { class: "msg user" }, t.deep ? h("div", { class: "tag", text: "DeepSearch" }) : null,
    t.files && t.files.length ? h("div", { class: "attach-row" }, t.files.map(f => h("span", { class: "file-chip" }, icon("paperclip", "sm"), h("span", { text: f })))) : null,
    h("div", { class: "bubble", text: t.content }));
}
function assistantMsg(t) {
  const body = h("div", { class: "body" });
  const el = h("div", { class: "msg assistant" }, h("img", { class: "who", src: "/favicon.svg?v=0.2.0", alt: "" }), body);
  const stepsBox = h("div", { class: "steps hidden" }); const stepsHead = h("button", { class: "steps-head" });
  const stepsBody = h("div", { class: "steps-body" }); stepsBox.append(stepsHead, stepsBody);
  stepsHead.onclick = () => stepsBox.classList.toggle("open");
  const reasoning = h("details", { class: "reasoning hidden" }, h("summary", {}, icon("bulb", "sm"), h("span", { text: "Thought process" })), h("pre"));
  const approvals = h("div"); const content = h("div", { class: "md" }); const images = h("div", { class: "gen-images hidden" });
  const typing = h("div", { class: "typing" }, h("i"), h("i"), h("i"));
  const errBox = h("div", { class: "err hidden" }); const actions = h("div", { class: "actions" });
  body.append(stepsBox, reasoning, approvals, typing, content, images, errBox, actions);
  const m = { el, t: { content: "", steps: [], images: [], ...t }, stepEls: [], reasoningText: "" };

  m.updateSteps = () => {
    const steps = m.t.steps; if (!steps.length) return; stepsBox.classList.remove("hidden");
    const running = steps.find(s => s.status === "running"); const srcCount = steps.reduce((n, s) => n + (s.sources || []).length, 0);
    const [ic, done, doing] = toolInfo((running || steps[steps.length - 1]).name);
    stepsHead.replaceChildren(...[running ? h("span", { class: "spin" }) : icon(ic, "sm"),
      h("span", { text: running ? doing + "…" : steps.length === 1 ? done : `${done} and ${steps.length - 1} more step${steps.length > 2 ? "s" : ""}` }),
      srcCount ? h("span", { class: "tag", text: `${srcCount} source${srcCount === 1 ? "" : "s"}` }) : null, h("span", { class: "chev" }, icon("chevron", "sm"))].filter(Boolean));
    stepsBody.replaceChildren(...steps.map(stepRow));
  };
  m.addText = (txt) => { m.t.content += txt; schedule(m); };
  m.render = () => {
    const { think, answer } = splitThink(m.t.content);
    if (think || m.reasoningText) { reasoning.classList.remove("hidden"); reasoning.querySelector("pre").textContent = (m.reasoningText + "\n" + think).trim(); }
    renderMd(content, answer);
    typing.classList.toggle("hidden", !!answer || !!m.done);
  };
  m.addReasoning = (txt) => { m.reasoningText += txt; reasoning.classList.remove("hidden"); reasoning.querySelector("pre").textContent = m.reasoningText; };
  m.setImages = () => { if (!m.t.images.length) return; images.classList.remove("hidden"); images.replaceChildren(...m.t.images.map(src => h("a", { href: src, target: "_blank" }, h("img", { src, alt: "Generated image", loading: "lazy" })))); };
  m.error = (txt) => { errBox.textContent = txt; errBox.classList.remove("hidden"); };
  m.approval = (ev) => approvals.append(approvalCard(ev));
  m.finish = () => {
    m.done = true; typing.classList.add("hidden"); m.render(); m.setImages();
    const text = splitThink(m.t.content).answer;
    actions.replaceChildren(...[
      h("button", { class: "icon-btn", title: "Copy", onclick: () => { navigator.clipboard.writeText(text); toast("Copied"); } }, icon("copy", "sm")),
      h("button", { class: "icon-btn", title: "Good answer", onclick: (e) => feedback(true, text, e.currentTarget) }, icon("thumb", "sm")),
      h("button", { class: "icon-btn", title: "Could be better", onclick: (e) => feedback(false, text, e.currentTarget) }, h("span", { class: "flip" }, icon("thumb", "sm"))),
      m.t.model ? h("span", { class: "model-tag", text: brainLabel(m.t.model) }) : null].filter(Boolean));
  };
  m.updateSteps(); m.render();
  if (t.error) m.error(t.error);
  if (t.content !== undefined && !t.streaming) m.finish();
  return m;
}
function stepRow(s) {
  const [ic, done, doing] = toolInfo(s.name);
  const row = h("div", { class: "step " + s.status }, h("span", { class: "ic" }, s.status === "running" ? h("span", { class: "spin" }) : icon(s.status === "blocked" ? "alert" : ic, "sm")));
  const col = h("div", {}, h("div", { class: "step-title", text: s.status === "running" ? doing + "…" : s.status === "blocked" ? "Blocked: " + doing.charAt(0).toLowerCase() + doing.slice(1) : done }),
    argSummary(s.args) ? h("div", { class: "step-arg", text: argSummary(s.args) }) : null,
    s.reason ? h("div", { class: "step-reason", text: s.reason }) : null);
  if (s.sources && s.sources.length) col.append(h("div", { class: "sources" }, s.sources.slice(0, 8).map((u, i) =>
    h("a", { class: "source", href: u, target: "_blank", rel: "noopener noreferrer nofollow", title: u }, h("b", { text: i + 1 }), h("span", { text: domain(u) })))));
  if (s.preview) {
    const pre = h("div", { class: "preview hidden", text: s.preview });
    col.append(h("button", { class: "preview-toggle", onclick: (e) => { pre.classList.toggle("hidden"); e.target.textContent = pre.classList.contains("hidden") ? "Show output" : "Hide output"; }, text: "Show output" }), pre);
  }
  row.append(col); return row;
}
function approvalCard(ev) {
  const [ic, done] = toolInfo(ev.tool); let pretty = ev.args;
  try { const o = JSON.parse(ev.args); pretty = o.code || o.command || JSON.stringify(o, null, 2); } catch (_) {}
  const card = h("div", { class: "approval", id: "ap-" + ev.id });
  const decide = async (allow) => {
    card.querySelectorAll("button").forEach(b => b.disabled = true);
    const r = await api("/api/approve", { method: "POST", body: { id: ev.id, allow } });
    if (r.error) toast(r.error, true);
  };
  card.append(h("div", { class: "approval-head" }, icon("alert"), h("span", { text: `Allow Argus to ${VERB[ev.tool] || "use " + ev.tool}?` })),
    h("p", { text: ev.reason.replace(/ \(policy: \w+\)/, "").replace(/^(\w+) is an? (\w+) tool$/, "This step needs your OK before it runs.") }), h("pre", { text: pretty }),
    h("div", { class: "approval-actions" }, h("button", { class: "btn primary", onclick: () => decide(true) }, icon("check", "sm"), "Allow once"),
      h("button", { class: "btn", onclick: () => decide(false) }, "Deny"),
      h("span", { class: "sandbox-note" }, icon("shield", "sm"), ev.tool.startsWith("run_") ? "Runs in the sandbox" : "Logged to audit")));
  return card;
}
function settleApproval(id, allow) {
  const card = $("ap-" + id); if (!card) return; card.classList.add("decided");
  card.querySelector(".approval-actions").replaceChildren(h("span", { class: "verdict " + (allow ? "yes" : "no"), text: allow ? "✓ Allowed" : "✕ Denied" }));
}
async function feedback(good, text, btn) {
  let note = "";
  if (!good) { note = prompt("What should Argus do differently next time?") || ""; }
  await api("/api/feedback", { method: "POST", body: { good, text, note } });
  btn.classList.add("on"); toast(good ? "Thanks! Argus will keep doing that." : "Noted. Argus will adapt.");
}
let rafPending = new Set();
function schedule(m) { if (rafPending.has(m)) return; rafPending.add(m); requestAnimationFrame(() => { rafPending.delete(m); m.render(); scrollDown(); }); }
function scrollDown(force) { const c = $("chat"); if (force || c.scrollHeight - c.scrollTop - c.clientHeight < 240) c.scrollTop = c.scrollHeight; }

// ---------------------------------------------------------------- send / stream
async function send() {
  const text = $("input").value.trim();
  if (!text || S.streaming) return;
  if (!S.brain) { openOnboarding(); return; }
  const files = S.files.slice(); S.files = []; renderFiles();
  $("input").value = ""; autosize(); showWelcome(false);
  $("thread").append(userMsg({ content: text, files: files.map(f => f.name), deep: S.deep }));
  const m = assistantMsg({ streaming: true, model: S.brain }); $("thread").append(m.el); scrollDown(true);
  setStreaming(true);
  const ctrl = S.ctrl = new AbortController();
  try {
    const r = await fetch("/api/chat", { method: "POST", signal: ctrl.signal, credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Argus": "1" },
      body: JSON.stringify({ message: text, conversation_id: S.conv, model: S.brain, persona: S.persona, think: S.think, deep: S.deep, purpose: S.conv ? undefined : S.purpose, attachments: files.map(f => f.path) }) });
    if (r.status === 401) { location.href = "/login"; return; }
    if (!r.ok) { m.error((await r.json().catch(() => ({}))).error || "Request failed"); m.finish(); return; }
    const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
    while (true) {
      const { value, done } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true }); let i;
      while ((i = buf.indexOf("\n")) >= 0) { const line = buf.slice(0, i); buf = buf.slice(i + 1); if (line.trim()) handle(JSON.parse(line), m); }
    }
  } catch (e) { if (e.name !== "AbortError") m.error("Connection lost: " + e.message); }
  finally { setStreaming(false); m.finish(); setDeep(false); loadConvs(); }
}
function handle(ev, m) {
  switch (ev.type) {
    case "conversation": if (!S.conv) { S.conv = ev.id; history.replaceState(null, "", "#c/" + ev.id); } break;
    case "text": m.addText(ev.text); break;
    case "reasoning": m.addReasoning(ev.text); break;
    case "tool_call": m.t.steps.push({ name: ev.name, args: ev.args, status: "running" }); m.updateSteps(); scrollDown(); break;
    case "tool_result": { const s = m.t.steps.find(s => s.status === "running");
      if (s) Object.assign(s, { status: "done", preview: ev.preview, sources: ev.sources }); m.t.images.push(...(ev.images || [])); m.setImages(); m.updateSteps(); break; }
    case "blocked": { const s = m.t.steps.find(s => s.status === "running"); if (s) Object.assign(s, { status: "blocked", reason: ev.reason }); m.updateSteps(); break; }
    case "approval": m.approval(ev); scrollDown(true); break;
    case "approval_done": settleApproval(ev.id, ev.allow); break;
    case "error": m.error(ev.text); break;
  }
}
function setStreaming(on) {
  S.streaming = on; const b = $("sendBtn"); b.replaceChildren(icon(on ? "stop" : "arrowUp"));
  b.classList.toggle("stop", on); b.title = on ? "Stop" : "Send"; b.disabled = !on && !$("input").value.trim();
}
async function stopRun() { if (S.conv) await api("/api/stop", { method: "POST", body: { conversation_id: S.conv } }); S.ctrl?.abort(); }
$("sendBtn").onclick = () => S.streaming ? stopRun() : send();

// ---------------------------------------------------------------- composer
const input = $("input");
function autosize() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 240) + "px"; if (!S.streaming) $("sendBtn").disabled = !input.value.trim(); }
input.addEventListener("input", autosize);
input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } });
function setThink(on) { S.think = on; $("thinkBtn").classList.toggle("on", on); }
function setDeep(on) { S.deep = on; $("deepBtn").classList.toggle("on", on); }
$("thinkBtn").onclick = () => { setThink(!S.think); store.set("think", S.think); };
$("deepBtn").onclick = () => setDeep(!S.deep);
$("attachBtn").onclick = () => $("fileInput").click();
$("fileInput").onchange = (e) => { uploadFiles([...e.target.files]); e.target.value = ""; };
async function uploadFiles(files) {
  for (const f of files) {
    const fd = new FormData(); fd.append("file", f);
    const chip = { name: f.name, path: null, uploading: true }; S.files.push(chip); renderFiles();
    const r = await api("/api/upload", { method: "POST", body: fd });
    if (r.error) { S.files = S.files.filter(x => x !== chip); toast(r.error, true); } else Object.assign(chip, { path: r.path, uploading: false });
    renderFiles();
  }
}
function renderFiles() {
  $("fileChips").replaceChildren(...S.files.map(f => h("span", { class: "file-chip" }, f.uploading ? h("span", { class: "spin" }) : icon("paperclip", "sm"),
    h("span", { text: f.name }), h("button", { onclick: () => { S.files = S.files.filter(x => x !== f); renderFiles(); } }, icon("x", "sm")))));
}
const comp = $("composer");
comp.addEventListener("dragover", (e) => { e.preventDefault(); comp.classList.add("drag"); });
comp.addEventListener("dragleave", () => comp.classList.remove("drag"));
comp.addEventListener("drop", (e) => { e.preventDefault(); comp.classList.remove("drag"); uploadFiles([...e.dataTransfer.files]); });
input.addEventListener("paste", (e) => { const fs = [...(e.clipboardData?.files || [])]; if (fs.length) { e.preventDefault(); uploadFiles(fs); } });

// ---------------------------------------------------------------- drawer: profile / memory / knowledge
let drawerTab = "profile";
function openDrawer(tab) { drawerTab = tab || drawerTab; $("drawer").classList.add("open"); renderDrawer(); }
$("drawerClose").onclick = () => $("drawer").classList.remove("open");
$("drawerTabs").onclick = (e) => { const t = e.target.closest(".tab"); if (t) { drawerTab = t.dataset.tab; renderDrawer(); } };
async function renderDrawer() {
  document.querySelectorAll("#drawerTabs .tab").forEach(t => t.classList.toggle("active", t.dataset.tab === drawerTab));
  const body = $("drawerBody"); body.replaceChildren(h("div", { class: "typing" }, h("i"), h("i"), h("i")));
  if (drawerTab === "profile") {
    const prof = await api("/api/profile");
    const LABELS = { answer_style: "How you like answers", writing_style: "Your writing style", interests: "Interests (comma separated)" };
    const PH = { name: "What should Argus call you?", location: "City, country (for weather & local news)", timezone: "e.g. Asia/Dhaka", language: "e.g. English, Bangla",
      interests: "AI, startups, cricket…", goals: "What are you working towards?", projects: "What are you building?", answer_style: "Short and direct, with sources…" };
    const fields = S.state.profile_fields.map(f => h("div", { class: "field" }, h("label", { for: "pf-" + f, text: LABELS[f] || (f[0].toUpperCase() + f.slice(1).replace("_", " ")) }),
      (["goals", "projects", "notes", "family"].includes(f) ? h("textarea", { id: "pf-" + f, rows: 2, placeholder: PH[f] || "" }) : h("input", { id: "pf-" + f, placeholder: PH[f] || "" }))));
    body.replaceChildren(h("p", { class: "hint", text: "Argus tailors every answer to this. It's stored encrypted on this Mac, and the brain you chose sees it as context." }), ...fields,
      h("button", { class: "btn primary block", onclick: async () => {
        const data = {}; S.state.profile_fields.forEach(f => data[f] = $("pf-" + f).value);
        S.state.profile = await api("/api/profile", { method: "POST", body: data }); renderMe(); renderWelcome(); toast("Profile saved");
      } }, "Save profile"));
    S.state.profile_fields.forEach(f => $("pf-" + f).value = prof[f] || "");
  } else if (drawerTab === "skills") {
    return renderSkills(body);
  } else if (drawerTab === "memory") {
    const mems = await api("/api/memories"); $("memCount").textContent = mems.length;
    const add = h("input", { class: "input", placeholder: "Tell Argus something to remember…" });
    const addBtn = h("button", { class: "btn", onclick: async () => { if (!add.value.trim()) return; const r = await api("/api/memories", { method: "POST", body: { fact: add.value } });
      if (r.error) toast(r.error, true); else renderDrawer(); } }, icon("plus", "sm"));
    add.onkeydown = (e) => { if (e.key === "Enter") addBtn.click(); };
    body.replaceChildren(h("p", { class: "hint", text: "Facts Argus keeps across chats. It saves things you tell it, and you can add or delete anything here." }),
      h("div", { class: "row" }, add, addBtn), h("div", { class: "section-title", text: `${mems.length} memories` }),
      ...(mems.length ? mems.map(m => h("div", { class: "mem" }, h("p", {}, m.fact, h("small", { text: `${m.ts.slice(0, 10)} · ${m.source || "assistant"}` })),
        h("button", { class: "icon-btn", title: "Forget", onclick: async () => { await api(`/api/memories/${m.id}`, { method: "DELETE" }); renderDrawer(); } }, icon("trash", "sm"))))
        : [h("p", { class: "hint", text: "No memories yet." })]));
  } else {
    const notes = await api("/api/notes"); $("kbCount").textContent = notes.length;
    const fi = h("input", { type: "file", multiple: true, hidden: true });
    const drop = h("div", { class: "drop", onclick: () => fi.click() }, icon("upload", "lg"), h("div", {}, h("b", { text: "Drop documents to teach Argus" })),
      h("small", { text: "PDF, Word, Excel, PowerPoint, Markdown, code… encrypted, searched privately" }));
    const learn = async (files) => { for (const f of files) { const fd = new FormData(); fd.append("file", f); toast("Learning " + f.name + "…");
      const r = await api("/api/notes", { method: "POST", body: fd }); r.error ? toast(r.error, true) : toast(`Learned ${r.name} (${r.passages} passages)`); } renderDrawer(); };
    fi.onchange = () => learn([...fi.files]);
    drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("drag"); }; drop.ondragleave = () => drop.classList.remove("drag");
    drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("drag"); learn([...e.dataTransfer.files]); };
    body.replaceChildren(drop, fi, h("p", { class: "hint", text: "Argus searches these when they're relevant. For whole folders, run: argus learn ~/Notes" }),
      h("div", { class: "section-title", text: `${notes.length} documents` }),
      ...notes.map(n => h("div", { class: "mem" }, icon("book", "sm"), h("p", {}, n.name, h("small", { text: `${n.passages} passages` })),
        h("button", { class: "icon-btn", title: "Remove", onclick: async () => { await api(`/api/notes?source=${encodeURIComponent(n.source)}`, { method: "DELETE" }); renderDrawer(); } }, icon("trash", "sm")))));
  }
}

async function renderSkills(body) {
  const r = await api("/api/skills"); const list = r.skills || []; const st = r.status || {};
  $("skillCount").textContent = list.filter(s => s.enabled).length;
  const fi = h("input", { type: "file", accept: ".zip,.md", hidden: true });
  fi.onchange = async () => { const f = fi.files[0]; if (!f) return; const fd = new FormData(); fd.append("file", f);
    const res = await api("/api/skills/upload", { method: "POST", body: fd }); res.error ? toast(res.error, true) : toast(`Added the skill ${res.name}`); renderDrawer(); };
  const sync = (latest) => async (e) => { e.target.disabled = true; toast(latest ? "Checking GitHub for newer skills…" : "Installing skills…");
    const res = await api("/api/skills/sync", { method: "POST", body: { latest } }); res.error ? toast(res.error, true) : toast(`${res.installed.length} skills installed`); renderDrawer(); };
  const row = (s) => h("div", { class: "skill" + (s.enabled ? "" : " off") },
    h("div", { class: "skill-top" }, h("b", { text: s.name }), h("span", { class: "pilltag " + (s.source === "custom" ? "ask" : "muted-pill"), text: s.source === "custom" ? "yours" : "Anthropic" }),
      h("span", { class: "spacer" }),
      s.source === "custom" ? h("button", { class: "icon-btn", title: "Remove", onclick: async () => { if (!confirm(`Remove the skill ${s.name}?`)) return; await api(`/api/skills/${s.name}`, { method: "DELETE" }); renderDrawer(); } }, icon("trash", "sm")) : null,
      h("button", { class: "switch" + (s.enabled ? " on" : ""), role: "switch", "aria-checked": String(s.enabled), title: "On / off",
        onclick: async () => { await api(`/api/skills/${s.name}`, { method: "POST", body: { enabled: !s.enabled } }); renderDrawer(); } })),
    h("small", { text: s.description }));
  const skipped = Object.entries(st.skipped || {});
  body.replaceChildren(
    h("p", { class: "hint", text: "Instruction packs Argus and your teammates load when a task needs them: art and posters, GIFs, themes, internal comms, MCP servers and more. Word, Excel, PowerPoint and PDF files come from Argus' own tools." }),
    list.length ? null : h("div", { class: "callout" }, icon("sparkles", "sm"), h("div", {}, h("b", { text: "No skills installed yet. " }), h("span", { text: "Argus installs Anthropic's open-source skills on first start; it needs git and internet." }))),
    h("div", { class: "row" }, h("button", { class: "btn", onclick: sync(false) }, icon("upload", "sm"), list.length ? "Reinstall" : "Install now"),
      h("button", { class: "btn ghost", onclick: sync(true) }, "Update from GitHub"), h("button", { class: "btn ghost", onclick: () => fi.click() }, icon("plus", "sm"), "Add your own"), fi),
    st.commit ? h("small", { class: "muted", text: `Anthropic skills at ${st.commit.slice(0, 7)}${st.commit === st.pinned ? " (the reviewed version)" : ""} · ${(st.synced || "").slice(0, 10)}` }) : null,
    h("div", { class: "section-title", text: `${list.filter(s => s.enabled).length} of ${list.length} on` }), ...list.map(row),
    skipped.length ? h("p", { class: "hint", text: "Not installed: " + skipped.map(([n, why]) => `${n} (${why})`).join(", ") + ". Anthropic's docx, pdf, pptx and xlsx skills are licensed for use inside Anthropic's products only; Argus covers those formats with make_docx, make_xlsx, make_pptx, make_pdf and read_file." }) : null,
    h("p", { class: "hint", text: "Your own skill: a .zip of a folder with SKILL.md (name and description in its frontmatter), or a single SKILL.md." }));
}

// ---------------------------------------------------------------- modals
function modal(build) {
  const back = h("div", { class: "backdrop" }); const box = h("div", { class: "modal", role: "dialog", "aria-modal": "true" });
  const prev = document.activeElement;
  const close = () => { back.remove(); if (prev && prev.isConnected) prev.focus?.({ preventScroll: true }); };
  back.onclick = (e) => { if (e.target === back) close(); };
  box.append(h("button", { class: "icon-btn close", title: "Close", "aria-label": "Close", onclick: close }, icon("x"))); back.append(box); document.body.append(back);
  build(box, close);
  const title = box.querySelector("h2"); if (title) { title.id = title.id || "dlg-" + Math.random().toString(36).slice(2, 8); box.setAttribute("aria-labelledby", title.id); }
  if (!matchMedia("(pointer: coarse)").matches) box.querySelector("input:not([type=hidden]), textarea, select")?.focus({ preventScroll: true });
  return close;
}
function openOnboarding() {
  modal((box, close) => {
    box.append(h("h2", { text: S.brain ? "Connect a brain" : "Choose Argus's brain" }),
      h("p", { class: "sub", text: "You sign in yourself, on the provider's own page. Argus never sees your password." }));
    const flow = h("div", { class: "flow hidden" });
    const done = async (msg) => { toast(msg); await loadState(); close(); };
    const card = (ic, title, sub, badge, fn, active) => h("button", { class: "brain-card" + (active ? " active" : ""), onclick: fn },
      badge ? h("span", { class: "badge", text: badge }) : null, h("div", { class: "logo-box" }, icon(ic)), h("b", { text: title }), h("span", { text: sub }));
    const has = (pred) => S.state.brains.some(pred);
    box.append(h("div", { class: "brains" },
      card("sparkles", "Claude", "Use your Claude Pro/Max subscription", "Recommended", () => claudeFlow(flow, done), has(b => b.value === "claude-code")),
      card("globe", "ChatGPT", "Use your ChatGPT Plus/Pro subscription", null, () => chatgptFlow(flow, done), has(b => b.value.startsWith("chatgpt"))),
      card("key", "API key", "OpenAI, Gemini, Grok, DeepSeek, Qwen, Kimi, GLM…", null, () => keyFlow(flow, done), has(b => b.label.includes("API key"))),
      card("cpu", "Local model", "Fully private, runs on this computer", null, () => localFlow(flow, done), has(b => b.label.includes("local")))), flow);
  });
}
// First run: you came in with the terminal link, so pick a password you'll remember (for other browsers and devices).
const PASS_WORDS = ("amber anchor apple arrow aspen autumn badge bamboo banjo beacon berry birch bison blossom breeze brook " +
  "cactus camel candle canyon carbon cedar cello cherry cinder citrus clover cobalt comet copper coral cosmos cotton crane " +
  "crystal cypress daisy delta denim desert dolphin dragon drift eagle ember falcon fennel fern fiesta fjord flint forest " +
  "fossil fox galaxy garden gecko ginger glacier granite gravel harbor hazel heron honey horizon husky iris island ivory jade " +
  "jasmine jungle kayak kettle kiwi koala lagoon lantern lava lemon lilac linen lotus lunar magnet mango maple marble meadow " +
  "melon meteor mint mirror monsoon mosaic moss nebula nectar noble nutmeg oasis ocean olive onyx opal orbit orchid otter " +
  "panda papaya pebble pepper piano pine planet plum polar poppy prairie prism pumpkin quartz quill rabbit radar rain raven " +
  "reef ripple river robin rocket rose ruby saffron sage salmon sapphire satin scarlet sequoia shadow shell sierra silver " +
  "sky slate snow solar sparrow spice spruce star stone storm summit sunset swan tango thistle thunder tiger timber topaz " +
  "tulip tundra turtle umber valley velvet violet volcano walnut wave willow winter wolf zebra zephyr").split(" ");
function suggestPassphrase() {
  const r = new Uint32Array(6); crypto.getRandomValues(r);
  return [0, 1, 2, 3, 4].map(i => PASS_WORDS[r[i] % PASS_WORDS.length]).join("-") + "-" + (r[5] % 90 + 10);
}
function openPasswordSetup(then) {
  const closeIt = modal((box, close) => {
    const user = h("input", { type: "text", name: "username", value: "argus", autocomplete: "username", hidden: true });
    const pw = h("input", { class: "input", type: "password", placeholder: "At least 12 characters", autocomplete: "new-password", id: "setupPw" });
    const pw2 = h("input", { class: "input", type: "password", placeholder: "Type it again", autocomplete: "new-password" });
    const hint = h("p", { class: "hint", text: "Tip: a few random words are easy to remember and hard to guess." });
    const show = h("button", { class: "btn small ghost", type: "button", onclick: () => {
      const t = pw.type === "password" ? "text" : "password"; pw.type = pw2.type = t; show.lastChild.textContent = t === "text" ? "Hide" : "Show"; } }, icon("lock", "sm"), h("span", { text: "Show" }));
    const suggest = h("button", { class: "btn small ghost", type: "button", onclick: () => {
      const p = suggestPassphrase(); pw.value = pw2.value = p; pw.type = pw2.type = "text"; show.lastChild.textContent = "Hide";
      hint.textContent = "Write it down or let your browser save it. You can change it any time under Security."; check(); } }, icon("sparkles", "sm"), "Suggest a passphrase");
    const save = h("button", { class: "btn primary", type: "submit", disabled: true, text: "Save password" });
    const check = () => {
      const ok = pw.value.length >= 12 && pw.value === pw2.value; save.disabled = !ok;
      if (pw.value && pw.value.length < 12) hint.textContent = `${12 - pw.value.length} more character${12 - pw.value.length === 1 ? "" : "s"} to go.`;
      else if (pw2.value && pw.value !== pw2.value) hint.textContent = "The two don't match yet.";
      else if (ok) hint.textContent = "Looks good.";
    };
    pw.oninput = pw2.oninput = check;
    const form = h("form", { class: "setup-pw", onsubmit: async (e) => {
      e.preventDefault(); save.disabled = true;
      const r = await api("/api/password/setup", { method: "POST", body: { new: pw.value } });
      if (r.error) { toast(r.error, true); save.disabled = false; return; }
      S.state.password_chosen = true; toast("Password saved. Use it to sign in from any browser."); close(); then?.();
    } }, user,
      h("div", { class: "field" }, h("label", { for: "setupPw", text: "New password" }), pw),
      h("div", { class: "field" }, h("label", { text: "Confirm" }), pw2),
      h("div", { class: "row-actions" }, show, suggest), hint,
      h("div", { class: "modal-actions" },
        h("button", { class: "btn ghost", type: "button", onclick: () => { try { sessionStorage.setItem("argus-skip-pw", "1"); } catch (_) {} close(); then?.(); }, text: "Later" }), save));
    box.append(h("div", { class: "setup-icon" }, h("img", { src: "/favicon.svg?v=0.2.0", alt: "" })),
      h("h2", { text: "Welcome! Choose your password" }),
      h("p", { class: "sub", text: "You came in with the one-time link. Pick a password so you can sign in from this or another browser. Argus keeps it encrypted on this computer." }),
      form);
    setTimeout(() => pw.focus(), 50);
  });
  return closeIt;
}
function showFlow(flow, ...kids) { flow.classList.remove("hidden"); flow.replaceChildren(...kids); }
async function claudeFlow(flow, done) {
  showFlow(flow, h("div", { class: "typing" }, h("i"), h("i"), h("i")));
  const r = await api("/api/auth/claude/start", { method: "POST", body: {} });
  if (r.signed_in) { await api("/api/prefs", { method: "POST", body: { brain: "claude-code" } }); return done("Signed in with Claude"); }
  if (r.error) return showFlow(flow, h("div", { class: "err", text: r.error }));
  const code = h("input", { class: "input", placeholder: "Paste the code from Claude", autocomplete: "off" });
  const status = h("div");
  const submit = h("button", { class: "btn primary", onclick: async () => {
    submit.disabled = true; submit.textContent = "Checking…";
    const res = await api("/api/auth/claude/code", { method: "POST", body: { code: code.value } });
    if (res.signed_in) return done("Signed in with Claude ✓");
    status.replaceChildren(h("div", { class: "err", text: res.error || "Didn't work, try again." })); submit.disabled = false; submit.textContent = "Finish sign-in";
  } }, "Finish sign-in");
  showFlow(flow, h("ol", { class: "steps-list" },
    h("li", {}, "A Claude sign-in page opened in your browser. If not, ", h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer", text: "open it here" }), "."),
    h("li", { text: "Sign in and click Authorize. Claude then shows you a code." }),
    h("li", { text: "Paste that code here:" })), h("div", { class: "row" }, code, submit), status);
  code.focus();
}
async function chatgptFlow(flow, done) {
  showFlow(flow, h("div", { class: "typing" }, h("i"), h("i"), h("i")));
  const r = await api("/api/auth/chatgpt/start", { method: "POST", body: {} });
  if (r.signed_in) return done("Signed in with ChatGPT");
  if (r.error) return showFlow(flow, h("div", { class: "err", text: r.error }));
  const check = h("button", { class: "btn primary", onclick: async () => { const s = await api("/api/auth/chatgpt/check"); s.signed_in ? done("Signed in with ChatGPT ✓") : toast("Not approved yet", true); } }, "I've approved it");
  showFlow(flow, h("ol", { class: "steps-list" },
    h("li", {}, "Open ", h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer", text: domain(r.url) })),
    h("li", {}, "Enter this code: ", h("div", { class: "code-big", text: r.code || "—" })),
    h("li", { text: "Approve, then come back." })), check,
    h("p", { class: "hint", text: "Never share this code. This route is unofficial (via LiteLLM), so make sure your OpenAI plan allows it." }));
}
function keyFlow(flow, done) {
  const sel = h("select", { class: "input" }, S.state.api_providers.map(p => h("option", { value: p, text: p })));
  const key = h("input", { class: "input", type: "password", placeholder: "Paste your API key", autocomplete: "off" });
  showFlow(flow, h("div", { class: "field" }, h("label", { text: "Provider" }), sel), h("div", { class: "field" }, h("label", { text: "API key" }), key),
    h("button", { class: "btn primary", onclick: async () => { const r = await api("/api/auth/apikey", { method: "POST", body: { provider: sel.value, key: key.value } });
      key.value = ""; r.error ? toast(r.error, true) : done("Key saved, encrypted"); } }, "Save key"),
    h("p", { class: "hint", text: "Stored encrypted on this Mac (key in your Keychain). Never shown again, and scrubbed from logs and tool calls." }));
}
function localFlow(flow, done) {
  const locals = S.state.brains.filter(b => b.label.includes("local"));
  if (!locals.length) return showFlow(flow, h("p", { class: "hint", text: "No local models found. Install Ollama (ollama.com) and run: ollama pull qwen3:14b" }));
  showFlow(flow, ...locals.map(b => h("button", { class: "menu-item", onclick: async () => { await api("/api/prefs", { method: "POST", body: { brain: b.value } }); done("Using " + b.value); } },
    icon("cpu", "sm"), h("span", { text: b.value.replace("ollama_chat/", "") }))));
}
async function openSecurity() {
  const s = await api("/api/security");
  modal((box) => {
    const card = (k, v, ok) => h("div", { class: "sec-card" }, h("div", { class: "k", text: k }), h("div", { class: "v" }, h("span", { class: ok ? "ok-ic" : "warn-ic" }, icon(ok ? "check" : "alert", "sm")), v));
    const cur = h("input", { class: "input", type: "password", placeholder: "Current password" });
    const nw = h("input", { class: "input", type: "password", placeholder: "New password (12+ characters)" });
    box.append(h("h2", { text: "Security" }), h("p", { class: "sub", text: "Layered defences, all on. Details in SECURITY.md." }),
      h("div", { class: "sec-grid" },
        card("Code sandbox", s.sandbox === "docker" ? `Docker · ${s.docker_context || "default VM"}` : s.sandbox, s.sandbox === "docker"),
        card("Encryption key", s.key_backend === "keyring" ? "macOS Keychain" : "Key file", s.key_backend === "keyring"),
        card("Audit log", s.audit_detail, s.audit_ok),
        card("Prompt-injection guard", s.taint_escalation ? "On: risky steps need you" : "Off", s.taint_escalation),
        card("Running code", `Policy: ${s.policy.exec}`, s.policy.exec !== "allow"),
        card("Web page", "Strict CSP · same-origin · no trackers", true)),
      h("div", { class: "section-title", text: "Recent tool decisions" }),
      s.recent.length ? h("table", { class: "audit" }, s.recent.slice(0, 15).map(e => h("tr", {},
        h("td", { text: e.ts.slice(5, 16).replace("T", " ") }), h("td", {}, h("b", { text: toolInfo(e.tool)[1] || e.tool })),
        h("td", {}, h("span", { class: "pilltag " + (e.approved ? "allow" : e.decision === "deny" ? "deny" : "ask"), text: e.approved ? "allowed" : e.decision === "deny" ? "denied" : "declined" }),
          e.tainted ? h("span", { class: "pilltag ask", text: "after web content" }) : null))))
        : h("p", { class: "hint", text: "No tool calls yet." }),
      h("div", { class: "section-title", text: "Change web password" }),
      h("div", { class: "row" }, cur, nw, h("button", { class: "btn", onclick: async () => {
        const r = await api("/api/password", { method: "POST", body: { current: cur.value, new: nw.value } });
        if (r.error) toast(r.error, true); else { toast("Password changed. Please sign in again."); setTimeout(() => location.href = "/login", 1200); } } }, "Change")));
  });
}
$("securityBtn").onclick = openSecurity;

// ---------------------------------------------------------------- chrome: theme, sidebar, shortcuts
function applyTheme(t) {
  document.documentElement.dataset.theme = t; store.set("theme", t); try { localStorage.setItem("argus-theme", t); } catch (_) {}
  $("hlDark").disabled = t === "light"; $("hlLight").disabled = t !== "light";
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", t === "light" ? "#f7f7fa" : "#0b0d12");
  $("themeIcon").replaceChildren(icon(t === "light" ? "moon" : "sun", "sm"));
  $("themeLabel").textContent = t === "light" ? "Dark mode" : "Light mode";
}
applyTheme(store.get("theme", matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"));
$("themeBtn").onclick = () => applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
// the account menu: profile, memory, settings, security, theme, sign out, quit
function meMenu(open) {
  const m = $("meMenu"); open = open ?? m.classList.contains("hidden");
  m.classList.toggle("hidden", !open); $("meBtn").setAttribute("aria-expanded", String(open)); $("meBtn").classList.toggle("open", open);
}
$("meBtn").onclick = (e) => { e.stopPropagation(); meMenu(); };
$("meMenu").onclick = (e) => { if (e.target.closest(".me-item") && e.target.closest("#themeBtn") === null) meMenu(false); };
document.addEventListener("click", (e) => { if (!e.target.closest("#meMenu") && !e.target.closest("#meBtn")) meMenu(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") meMenu(false); });
$("meProfile").onclick = () => openDrawer("profile");
$("meMemory").onclick = () => openDrawer("memory");
$("meSettings").onclick = () => window.settingsHome ? settingsHome() : showView("settings");
$("meSecurity").onclick = () => openSecurity();
$("quitBtn").onclick = async () => {
  if (!confirm("Quit Argus? Your AI team stops until you open the app again.")) return;
  await api("/api/quit", { method: "POST", body: {} }).catch(() => {});
  document.body.innerHTML = '<main class="login-card stopped-card"><h1>Argus has stopped</h1><p class="sub">Open the Argus app again to continue.</p></main>';
};
$("logoutBtn").onclick = async () => { await api("/api/logout", { method: "POST", body: {} }); location.href = "/login"; };
$("collapseBtn").onclick = () => { $("app").classList.add("collapsed"); $("expandBtn").classList.remove("hidden"); };
$("expandBtn").onclick = () => { $("app").classList.remove("collapsed"); $("expandBtn").classList.add("hidden"); };
$("openSideBtn").onclick = () => $("app").classList.add("side-open");
function closeSide() { $("app").classList.remove("side-open"); }
$("closeSideBtn").onclick = closeSide;
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); newChat(); }
  if (e.key === "Escape") { closeMenus(); $("drawer").classList.remove("open"); [...document.querySelectorAll(".backdrop")].pop()?.querySelector(".modal > .close")?.click(); }
  if ((e.metaKey || e.ctrlKey) && /^[1-9]$/.test(e.key) && window.menuShortcut) { e.preventDefault(); menuShortcut(+e.key - 1); }
});

// ---------------------------------------------------------------- boot
// ---------------------------------------------------------------- updates: a bar under the top bar
const UPD = { hidden: false, timer: null };
async function updateBar(d) {
  d = d || await api("/api/update?refresh=1");
  document.getElementById("updateBar")?.remove();
  if (!d || d.error) return;
  const bar = (cls, ...kids) => { const el = h("div", { class: "update-bar " + cls, id: "updateBar" }, ...kids);
    document.querySelector(".main .topbar").after(el); return el; };
  const link = (text, href) => h("a", { href, target: "_blank", rel: "noopener", text });
  const job = d.job || {};
  if (["downloading", "installing", "restarting"].includes(job.phase)) {
    const pct = job.total ? Math.round(100 * job.done / job.total) : 0;
    const text = job.phase === "downloading" ? `Downloading Argus ${d.latest}… ${pct ? pct + "%" : ""}`
      : job.phase === "installing" ? "Installing… Argus will restart by itself." : "Restarting Argus…";
    bar("busy", icon("download", "sm"), h("span", { text }));
    clearTimeout(UPD.timer); UPD.timer = setTimeout(async () => updateBar(await api("/api/update")), 1000);
    return;
  }
  if (job.phase === "error" && job.error) {
    bar("err", icon("alert", "sm"), h("span", { text: `The update didn't install: ${job.error}` }), link("Download it yourself", d.url),
      h("button", { class: "btn tiny ghost", onclick: () => document.getElementById("updateBar")?.remove() }, "Close"));
    return;
  }
  if (d.just_updated) {
    bar("ok", icon("check", "sm"), h("span", { text: `Argus is updated to ${d.current}.` }), link("What's new", d.url),
      h("button", { class: "btn tiny ghost", onclick: async () => { await api("/api/update", { method: "PATCH", body: { seen: true } }); updateBar(); } }, "Close"));
    return;
  }
  if (!d.available || d.skipped || d.mode === "off" || UPD.hidden) return;
  const later = h("button", { class: "btn tiny ghost", onclick: () => { UPD.hidden = true; updateBar(d); } }, "Later");
  const skip = h("button", { class: "btn tiny ghost", onclick: async () => updateBar(await api("/api/update", { method: "PATCH", body: { skip: d.latest } })) }, "Skip this version");
  let act;
  if (d.kind === "source") act = h("span", { class: "muted", text: "Update with git pull." });
  else if (d.desktop && !d.cannot) act = h("button", { class: "btn tiny primary", onclick: async (e) => {
    e.target.disabled = true; const r = await api("/api/update/install", { method: "POST" });
    if (r.error) { toast(r.error, true); e.target.disabled = false; return; } updateBar(r); } }, d.ready ? "Restart to update" : "Update now");
  else act = link("Download", d.url);
  bar("", icon("sparkles", "sm"), h("span", {}, h("b", { text: `Argus ${d.latest} is available.` }), " ", link("What's new", d.url)),
    d.cannot && d.kind !== "source" ? h("small", { class: "muted", text: d.cannot }) : null, h("span", { class: "spacer" }), act, later, skip);
}
window.updateBar = updateBar;

(async function boot() {
  setThink(store.get("think", false));
  await loadState(); await loadConvs();
  const m = location.hash.match(/^#c\/([a-f0-9]{16})$/);
  const v = location.hash.match(/^#(team|board|approvals|drive|leads|browser|graph|autopilot|settings)(\?.*)?$/);
  const mate = location.hash.match(/^#mate\/([a-z0-9_-]{1,40})$/);
  if (m) openConv(m[1]);
  else if (mate && window.openMate) { showWelcome(true); openMate(mate[1]); }
  else if (v && window.showView) { showWelcome(true); showView(v[1]); if (v[2]) window.afterSignIn?.(new URLSearchParams(v[2].slice(1))); }
  else showWelcome(true);
  const needBrain = () => { if (!S.brain || !S.state.brain_chosen) openOnboarding(); };
  let skipped = false; try { skipped = sessionStorage.getItem("argus-skip-pw") === "1"; } catch (_) {}
  const owner = (S.state.me || { role: "owner" }).role === "owner";  // people the owner invited use the owner's brain and password setup
  if (!owner) {} else if (!S.state.password_chosen && !skipped) openPasswordSetup(needBrain); else needBrain();
  input.focus();
  setTimeout(() => updateBar().catch(() => {}), 2500);
})();
