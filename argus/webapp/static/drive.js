"use strict";
/* Argus Drive: every report, document and attachment in one place, grouped by project, goal, teammate or type.
   Uses helpers from app.js / team.js (h, icon, api, toast, pageHead, unchanged, renderMd, modal, ago). */

const DR = { q: "", by: store.get("driveBy", "project"), kind: "all", qTimer: null, open: {} };
const DR_BY = [["project", "Project"], ["goal", "Goal"], ["agent", "Teammate"], ["type", "Type"], ["none", "Date"]];
const DR_KIND = [["all", "Everything"], ["reports", "Reports"], ["files", "Files"], ["uploads", "Attachments"]];
const DR_ICON = { Report: "clipboard", PDF: "file", Word: "file", Excel: "chart", Spreadsheet: "chart", Slides: "layers",
  Text: "book", "Web page": "globe", Data: "code", Image: "image", Archive: "layers", File: "file" };

function drSize(n) { return n == null ? "" : n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`; }

async function renderDrive(soft) {
  const qs = new URLSearchParams({ q: DR.q, by: DR.by, kind: DR.kind });
  const d = await api("/api/drive?" + qs);
  if (unchanged("drive", d, soft) || T.view !== "drive") return;
  const keep = document.activeElement?.id === "driveSearch";
  const search = h("div", { class: "search board-search" }, icon("search", "sm"),
    h("input", { id: "driveSearch", placeholder: "Search reports and files", value: DR.q, autocomplete: "off",
      oninput: (e) => { clearTimeout(DR.qTimer); DR.qTimer = setTimeout(() => { DR.q = e.target.value.trim(); renderDrive(); }, 250); } }));
  const add = h("button", { class: "btn small primary", onclick: driveAdd }, icon("upload", "sm"), "Add files");
  const seg = (opts, cur, set) => h("div", { class: "seg" }, ...opts.map(([k, l]) => h("button", { class: cur === k ? "on" : "", onclick: () => set(k) }, l)));
  const bar = h("div", { class: "ap-bar dr-bar" },
    seg(DR_KIND, DR.kind, (k) => { DR.kind = k; renderDrive(); }),
    h("span", { class: "spacer" }), h("span", { class: "muted small", text: "Group by" }),
    seg(DR_BY, DR.by, (k) => { DR.by = k; store.set("driveBy", k); renderDrive(); }));
  const c = d.counts;
  const sub = `${c.report} report${c.report === 1 ? "" : "s"} · ${c.file} file${c.file === 1 ? "" : "s"} · ${c.upload} attachment${c.upload === 1 ? "" : "s"}. Files you add go to your output folder, where your teammates can find them too.`;
  const groups = d.groups.length ? d.groups.map(g => {
    const shut = DR.open[g.key] === false;
    return h("section", { class: "dr-group" },
      h("button", { class: "dr-ghead" + (shut ? " shut" : ""), onclick: () => { DR.open[g.key] = shut; renderDrive(); } },
        icon("chevron", "sm"), h("b", { text: g.label }), h("span", { class: "col-count", text: String(g.items.length) })),
      shut ? null : h("div", { class: "dr-list" }, ...g.items.slice(0, 200).map(drRow)));
  }) : [h("div", { class: "empty-state" }, icon("file"), h("p", { text: DR.q ? "Nothing matches." : "Reports and files your team makes, and files you attach, show up here." }))];
  $("page").replaceChildren(h("div", { class: "page-inner" }, pageHead("Drive", sub, search, add), bar, ...groups));
  if (keep) { const s = $("driveSearch"); s.focus(); s.setSelectionRange(s.value.length, s.value.length); }
}
window.renderDrive = renderDrive;

function drRow(i) {
  const meta = [i.kind, i.type !== "report" ? drSize(i.size) : null, DR.by !== "agent" ? i.agent_title : null,
    DR.by !== "project" && i.project?.name ? i.project.name : null, DR.by !== "goal" && i.goal ? "Goal: " + i.goal.title : null, ago(i.date)].filter(Boolean);
  const main = h("div", { class: "dr-main" }, h("b", { text: i.name }), h("small", { class: "muted", text: meta.join(" · ") }),
    i.type === "report" && i.excerpt ? h("small", { class: "dr-excerpt", text: i.excerpt }) : null);
  const acts = h("div", { class: "dr-acts" });
  if (i.type === "report") {
    acts.append(...(i.files || []).slice(0, 3).map(f => h("a", { class: "file-chip", href: "/api/files/" + encodeURIComponent(f), target: "_blank", rel: "noopener" }, icon("file", "sm"), h("span", { text: f }))));
  } else {
    acts.append(h("a", { class: "btn tiny ghost", href: i.url, target: "_blank", rel: "noopener", title: "Open or download" }, icon("download", "sm")));
    if (i.report) acts.append(h("button", { class: "btn tiny ghost", title: "The report it came from", onclick: () => drReport(i.report) }, icon("clipboard", "sm")));
  }
  const row = h("div", { class: "dr-row" + (i.type === "report" ? " clickable" : "") }, h("span", { class: "dr-ic" }, icon(DR_ICON[i.kind] || "file", "sm")), main, acts);
  if (i.type === "report") row.onclick = (e) => { if (!e.target.closest("a,button")) drReport(i.id); };
  return row;
}

async function drReport(id) {
  const r = await api("/api/team/runs/" + encodeURIComponent(id));
  if (r.error) return toast(r.error, true);
  modal((box, close) => {
    box.classList.add("wide");
    const md = h("div", { class: "md dr-report" }); renderMd(md, r.report || r.error || "_No report._");
    const links = h("div");
    const share = r.report ? h("button", { class: "btn", onclick: async () => {
      share.disabled = true; const x = await api("/api/pages", { method: "POST", body: { run_id: id } }); share.disabled = false;
      if (x.error) return toast(x.error, true);
      share.remove(); links.replaceChildren(pageLinks(x.page)); toast("Page ready: copy the link or download it");
    } }, icon("globe", "sm"), "Share as page") : "";
    box.append(h("h2", { text: r.title || "Report" }), h("p", { class: "sub", text: [r.agent, r.finished ? ago(r.finished) : "", r.model].filter(Boolean).join(" · ") }),
      md, fileChips(r.files) || "", links,
      h("div", { class: "modal-actions" }, share, h("button", { class: "btn ghost", onclick: close }, "Close")));
  });
}

function driveAdd() {
  const inp = h("input", { type: "file", multiple: true });
  inp.onchange = async () => {
    let n = 0;
    for (const f of inp.files) {
      const fd = new FormData(); fd.append("file", f);
      const r = await fetch("/api/drive", { method: "POST", body: fd, headers: { "X-CSRF": S.csrf || "" } }).then(x => x.json()).catch(e => ({ error: String(e) }));
      if (r.error) toast(`${f.name}: ${r.error}`, true); else n++;
    }
    if (n) { toast(`Added ${n} file${n === 1 ? "" : "s"}`); T.sig.drive = ""; renderDrive(); }
  };
  inp.click();
}
