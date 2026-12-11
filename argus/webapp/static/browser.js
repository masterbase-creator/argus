"use strict";
/* Argus Browser page (BIP): every browser session your agents use. Watch one live, pause it, take it over and drive
   it yourself, hand it back, replay its recording, and see usage. Uses helpers from app.js (h, icon, api, toast, $)
   and team.js (T, pageHead, agentName, ago, unchanged). Frames come from /api/browser/<id>/frame as JPEG blobs. */

const BR = { sel: null, tab: "live", loop: null, url: null, info: null, lastInput: 0 };

const BR_STATUS = { active: "Working", paused: "Paused by you", taken_over: "You're driving", suspended: "Suspended",
  crashed: "Recovering", closed: "Closed" };

const BR_ACT = { create: "Opened the session", open: "Opened a page", snapshot: "Looked at the page", read: "Read the page", observe: "Observed",
  click: "Clicked", type: "Typed", select: "Chose an option", press: "Pressed a key", scroll: "Scrolled", back: "Went back", wait: "Waited",
  tabs: "Tabs", screenshot: "Screenshot", click_xy: "Clicked a point", handoff: "Handed over", lease: "Took the session", release: "Let go",
  suspend: "Suspended", close: "Closed", crash: "Browser crashed", download: "Download", pause: "You paused it", take_over: "You took over",
  resume: "Handed back", human_click: "You clicked", human_open: "You opened a page", human_type: "You typed", human_key: "You pressed a key",
  human_scroll: "You scrolled", human_back: "You went back" };
function brSecs(s) { if (!s) return "0 min"; const m = Math.round(s / 60); return m < 60 ? `${m} min` : `${(m / 60).toFixed(1)} h`; }

async function renderBrowser(soft) {
  const page = $("page");
  const d = await api("/api/browser");
  if (T.view !== "browser") return;
  const sessions = d.sessions || [];
  if (soft && page.querySelector("#brList")) {  // keep the live view running: refresh only the list and numbers
    if (unchanged("browser", sessions.map(s => [s.id, s.status, s.holder, s.url, s.steps, s.tabs]), soft)) return;
    $("brList").replaceChildren(...brListItems(sessions));
    $("brStats").replaceChildren(...brStats(d));
    return;
  }
  T.sig.browser = JSON.stringify(sessions.map(s => [s.id, s.status, s.holder, s.url, s.steps, s.tabs]));
  if (!BR.sel || !sessions.find(s => s.id === BR.sel)) BR.sel = sessions[0]?.id || null;
  const head = pageHead("Browser", "Every browser your agents use: watch live, pause, take over, replay.",
    h("button", { class: "btn primary", onclick: brOpenNew }, icon("plus", "sm"), "Open a browser"));
  const body = sessions.length
    ? h("div", { class: "br-grid" }, h("div", { class: "br-list", id: "brList" }, ...brListItems(sessions)), h("div", { class: "br-detail", id: "brDetail" }))
    : h("div", { class: "empty" }, icon("globe", "lg"), h("b", { text: d.running ? "No browser sessions" : "No browser running" }),
        h("span", { text: "When Argus or a teammate opens a website, its session appears here, and you can watch it live. Ask in chat: \"open example.com and summarise it\", or open one yourself." }));
  page.replaceChildren(h("div", { class: "page-inner" }, head, h("div", { class: "br-stats", id: "brStats" }, ...brStats(d)), body,
    d.profiles?.length ? brProfiles(d.profiles) : null));
  if (BR.sel) brShow(BR.sel);
}

function brStats(d) {
  const m = d.metrics || {}; const today = Object.values(m.today || {});
  const sum = (k) => today.reduce((a, r) => a + (r[k] || 0), 0);
  const stat = (n, label, title) => h("div", { class: "br-stat", title: title || "" }, h("b", { text: String(n) }), h("span", { text: label }));
  return [stat(`${m.sessions_live || 0}/${m.max_sessions || 4}`, "live sessions", "Browser contexts open now / the most at once (browser.max_sessions)"),
    stat(sum("actions"), "actions today"), stat(sum("navigations"), "pages today"), stat(brSecs(sum("browser_seconds")), "browser time today"),
    stat(m.load_ms_avg ? m.load_ms_avg + " ms" : "–", "avg page action"),
    stat((m.host?.crashes || 0) + " / " + (m.host?.recoveries || 0), "crashes / recovered")];
}

function brListItems(sessions) {
  return sessions.map(s => h("button", { class: "br-item" + (s.id === BR.sel ? " active" : ""), onclick: (e) => { BR.sel = s.id; document.querySelectorAll(".br-item").forEach(b => b.classList.toggle("active", b === e.currentTarget)); brShow(s.id); } },
    h("span", { class: `br-dot st-${s.status}` }),
    h("span", { class: "br-item-main" }, h("b", { text: s.task || s.name }), h("small", { text: `${agentName(s.holder || s.owner)} · ${BR_STATUS[s.status] || s.status}` }),
      h("small", { class: "muted", text: s.url ? brHost(s.url) : "blank page" }))));
}
function brHost(u) { try { return new URL(u).hostname; } catch (_) { return u.slice(0, 60); } }

function brShow(id) {
  const box = $("brDetail"); if (!box) return;
  const tabs = h("div", { class: "tabs br-tabs" }, ["live", "recording"].map(t => h("button", { class: "tab" + (BR.tab === t ? " active" : ""),
    onclick: () => { BR.tab = t; brShow(id); } }, icon(t === "live" ? "play" : "clock", "sm"), t === "live" ? "Live" : "Recording")));
  const ctl = h("div", { class: "br-controls", id: "brControls" });
  const panel = h("div", { class: "br-panel" });
  box.replaceChildren(h("div", { class: "br-detail-head" }, h("div", { id: "brTitle" }), ctl), tabs, panel);
  brStop();
  if (BR.tab === "live") brLive(id, panel); else brRecording(id, panel);
}

function brControls(info) {
  const ctl = $("brControls"); if (!ctl || !info) return;
  const st = info.status;
  const b = (label, ic, op, primary, title) => h("button", { class: "btn small" + (primary ? " primary" : " ghost"), title: title || "", onclick: () => brOp(info.id, op) }, icon(ic, "sm"), label);
  const kids = [];
  if (st === "active") kids.push(b("Pause", "pause", "pause", false, "Stop the agent here; it waits until you resume"), b("Take over", "user", "takeover", true, "Drive this browser yourself"));
  if (st === "paused") kids.push(b("Resume", "play", "handback", true), b("Take over", "user", "takeover"));
  if (st === "taken_over") kids.push(b("Hand back", "play", "handback", true, "Let the agent continue from here"));
  if (st === "suspended" || st === "crashed") kids.push(b("Resume", "play", "resume", true));
  if (st !== "closed") kids.push(b("Suspend", "moon", "suspend", false, "Free its memory; it resumes where it was"), b("Close", "x", "close"));
  kids.push(b("Replay", "clock", "replay", false, "Re-run its recording in a new session, stopping before anything that needs your OK"));
  kids.push(h("button", { class: "btn small ghost", title: "Turn this recording into a reusable skill (you approve it first)", onclick: async (e) => {
    e.currentTarget.disabled = true; toast("Writing a skill from this recording…");
    const d = await api("/api/factory", { method: "POST", body: { recording: info.id } });
    if (d.error) { e.currentTarget.disabled = false; return toast(d.error, true); }
    apOpen("factory"); apDraft(d); } }, icon("sparkles", "sm"), "Save as skill"));
  ctl.replaceChildren(...kids);
  const title = $("brTitle");
  if (title) title.replaceChildren(h("b", { text: info.task || info.name }),
    h("small", { class: "muted", text: ` ${agentName(info.holder || info.owner)} · ${BR_STATUS[st] || st} · ${info.tabs} tab${info.tabs === 1 ? "" : "s"} · ${info.steps} steps${info.profile ? " · profile " + info.profile : ""}` }));
}

async function brOp(id, op) {
  if (op === "close" && !confirm("Close this browser session? Its sign-ins are saved to its profile.")) return;
  const r = await api(`/api/browser/${id}/${op}`, { method: "POST", body: {} });
  if (r.error) return toast(r.error, true);
  if (op === "replay") { toast(`Replay finished: ${r.steps.filter(s => s.result === "ok").length}/${r.steps.length} steps ran`); BR.sel = r.session; return renderBrowser(); }
  if (r.id) { BR.info = r; brControls(r); }
  renderBrowser(true);
}

function brLive(id, panel) {
  const img = h("img", { class: "br-screen", alt: "Live view of the browser" });
  const note = h("div", { class: "br-note muted", text: "Connecting…" });
  const urlIn = h("input", { class: "input", placeholder: "Go to an address…" });
  const typeIn = h("input", { class: "input", placeholder: "Type into the page…" });
  const keys = ["Enter", "Tab", "Escape", "Backspace", "PageDown", "PageUp"].map(k => h("button", { class: "btn small ghost", onclick: () => brInput(id, { type: "key", key: k }) }, k));
  const drive = h("div", { class: "br-drive hidden" },
    h("form", { class: "br-row", onsubmit: (e) => { e.preventDefault(); if (urlIn.value.trim()) brInput(id, { type: "open", url: /:\/\//.test(urlIn.value) ? urlIn.value.trim() : "https://" + urlIn.value.trim() }); } },
      h("button", { type: "button", class: "btn small ghost", title: "Back", onclick: () => brInput(id, { type: "back" }) }, "←"), urlIn, h("button", { class: "btn small" }, "Go")),
    h("form", { class: "br-row", onsubmit: (e) => { e.preventDefault(); if (typeIn.value) { brInput(id, { type: "type", text: typeIn.value }); typeIn.value = ""; } } },
      typeIn, h("button", { class: "btn small" }, "Type")), h("div", { class: "br-row br-keys" }, ...keys),
    h("p", { class: "muted small", text: "Click in the picture to click in the page; scroll over it to scroll. Never type passwords for Argus to see: sign in here only on sites you want Argus to use." }));
  img.onclick = (e) => {
    if (BR.info?.status !== "taken_over") return toast("Take over first to click in the page");
    const r = img.getBoundingClientRect(); const sx = (img.naturalWidth || 1280) / r.width; const sy = (img.naturalHeight || 860) / r.height;
    brInput(id, { type: "click", x: Math.round((e.clientX - r.left) * sx), y: Math.round((e.clientY - r.top) * sy) });
  };
  img.addEventListener("wheel", (e) => { if (BR.info?.status !== "taken_over") return; e.preventDefault();
    if (Date.now() - BR.lastInput > 120) { BR.lastInput = Date.now(); brInput(id, { type: "scroll", dy: Math.max(-1200, Math.min(1200, e.deltaY * 2)) }); } }, { passive: false });
  panel.replaceChildren(h("div", { class: "br-stage" }, img, note), drive);
  let busy = false;
  const tick = async () => {
    if (T.view !== "browser" || !document.body.contains(img)) return brStop();
    if (busy || document.hidden) return; busy = true;
    try {
      const r = await fetch(`/api/browser/${id}/frame`, { credentials: "same-origin", cache: "no-store" });
      if (r.status === 401) { location.href = "/login"; return; }
      const info = JSON.parse(r.headers.get("X-Session") || "null");
      if (info) { const changed = !BR.info || BR.info.status !== info.status || BR.info.id !== info.id; BR.info = info; if (changed) brControls(info);
        drive.classList.toggle("hidden", info.status !== "taken_over");
        note.textContent = info.status === "suspended" ? "Suspended: press Resume to bring it back." : info.status === "closed" ? "This session is closed." : info.url || ""; }
      if (r.status === 200) { const blob = await r.blob(); const u = URL.createObjectURL(blob); img.src = u; if (BR.url) URL.revokeObjectURL(BR.url); BR.url = u; }
      else if (r.status >= 400) { note.textContent = "This session isn't available."; }
    } catch (_) { note.textContent = "Lost the connection to the browser host…"; }
    finally { busy = false; }
  };
  tick(); BR.loop = setInterval(tick, 250);
}
function brStop() { clearInterval(BR.loop); BR.loop = null; }

async function brInput(id, ev) {
  const r = await api(`/api/browser/${id}/input`, { method: "POST", body: ev });
  if (r.error) toast(r.error, true);
}

async function brRecording(id, panel) {
  panel.replaceChildren(h("div", { class: "muted", text: "Loading the recording…" }));
  const ev = await api(`/api/browser/${id}/events`);
  if (ev.error) return panel.replaceChildren(h("div", { class: "muted", text: ev.error }));
  const info = (await api("/api/browser")).sessions?.find(s => s.id === id); if (info) { BR.info = info; brControls(info); }
  const rows = ev.slice().reverse().map(e => h("div", { class: "br-ev" + (e.ok === false ? " bad" : "") },
    e.frame ? h("a", { href: `/api/browser/${id}/${e.frame}`, target: "_blank", rel: "noopener" }, h("img", { class: "br-thumb", src: `/api/browser/${id}/${e.frame}`, alt: "", loading: "lazy" })) : h("span", { class: "br-thumb empty" }, icon("clock", "sm")),
    h("div", { class: "br-ev-main" }, h("b", { text: `${e.step ?? ""}. ${BR_ACT[e.action] || e.action}` + (e.agent && !String(e.action).startsWith("human_") ? ` · ${agentName(e.agent)}` : "") }),
      h("small", { text: [e.args ? Object.entries(e.args).map(([k, v]) => `${k}=${String(v).slice(0, 60)}`).join(" ") : "", e.target?.name ? `on ${e.target.role} "${e.target.name}"` : "", e.to ? `to ${agentName(e.to)}` : "", e.note || "", e.error || "", e.reason || ""].filter(Boolean).join(" · ") }),
      h("small", { class: "muted", text: [e.ms != null ? `${e.ms} ms` : "", e.url_after ? brHost(e.url_after) : "", new Date(e.t * 1000).toLocaleTimeString()].filter(Boolean).join(" · ") }))));
  panel.replaceChildren(rows.length ? h("div", { class: "br-events" }, ...rows) : h("div", { class: "muted", text: "Nothing recorded yet." }));
}

function brProfiles(profiles) {
  return h("div", { class: "card br-profiles" }, h("h3", { text: "Saved sign-ins (profiles)" }),
    h("p", { class: "muted small", text: "Encrypted on this computer. Agents' sessions start from a profile and save new sign-ins back to it. Add sign-ins with: argus browser login" }),
    ...profiles.map(p => h("div", { class: "br-prof" }, h("b", { text: p.name }), h("small", { class: "muted", text: `${p.cookies} cookies · ${p.sites.slice(0, 8).join(", ")}${p.sites.length > 8 ? "…" : ""}` }),
      h("button", { class: "btn small ghost", onclick: async () => { if (!confirm(`Forget every sign-in in profile "${p.name}"? Argus will be signed out of those sites.`)) return;
        const r = await api(`/api/browser/profiles/${p.name}`, { method: "DELETE" }); if (r.error) return toast(r.error, true); toast("Forgotten"); renderBrowser(); } }, icon("trash", "sm"), "Forget"))));
}

async function brOpenNew() {
  modal((box, close) => {
    const url = h("input", { class: "input", placeholder: "example.com", autofocus: true });
    const task = h("input", { class: "input", placeholder: "What is it for? (optional)" });
    box.append(h("h2", { text: "Open a browser" }), h("p", { class: "muted", text: "A new session you drive yourself, signed in with your saved profile. Hand it back to let Argus continue, or ask in chat." }),
      h("div", { class: "field" }, h("label", { text: "Address" }), url), h("div", { class: "field" }, h("label", { text: "Label" }), task),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"),
        h("button", { class: "btn primary", onclick: async () => {
          const r = await api("/api/browser/new", { method: "POST", body: { url: url.value.trim(), task: task.value.trim() || "opened by you" } });
          if (r.error) return toast(r.error, true); close(); BR.sel = r.id; BR.tab = "live"; renderBrowser(); } }, icon("globe", "sm"), "Open")));
    setTimeout(() => url.focus(), 50);
  });
}

window.renderBrowser = renderBrowser;
