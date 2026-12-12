"use strict";
/* Argus Graph page: your Personal Intelligence Graph. Browse the people, companies, projects, documents, sites, facts
   and events Argus knows, see how they connect and where each piece came from, and correct it: rename, retype,
   merge, delete, link and unlink. Uses helpers from app.js (h, icon, api, toast, modal, $) and team.js (T, pageHead,
   agentName, ago). */

const GR = { sel: null, q: "", type: "", data: null };
const GR_TYPE = { person: "People", company: "Companies", project: "Projects", document: "Documents", site: "Sites",
  topic: "Topics", fact: "Facts", event: "Events", place: "Places" };
const GR_ONE = { person: "Person", company: "Company", project: "Project", document: "Document", site: "Site", topic: "Topic",
  fact: "Fact", event: "Event", place: "Place" };
const GR_ICON = { person: "user", company: "building", project: "kanban", document: "file", site: "globe", topic: "hash",
  fact: "bulb", event: "calendar", place: "target" };
const GR_SRC = { you: "You", chat: "Your chat", email: "Email", crm: "CRM", note: "Your notes", memory: "Memory",
  browse: "Browsing", report: "Team report", agent: "An agent", watch: "A watch" };

async function renderGraph(soft) {
  if (soft && $("grList")) return;  // nothing changes on its own while you look; Sync refreshes
  const page = $("page");
  const d = await api(`/api/graph?q=${encodeURIComponent(GR.q)}&type=${GR.type}`);
  if (T.view !== "graph") return;
  GR.data = d;
  const s = d.stats || {};
  const head = pageHead("Graph", "Your Personal Intelligence Graph: who and what Argus knows, how it connects, and where each piece came from.",
    h("button", { class: "btn ghost", title: "Have the helper model read your recent chats for people, companies and facts", onclick: grLearn }, icon("sparkles", "sm"), "Learn from chats"),
    h("button", { class: "btn ghost", title: "Bring in new CRM leads, memories, notes, reports and browsing", onclick: grSync }, icon("activity", "sm"), "Sync"),
    h("button", { class: "btn primary", onclick: grAdd }, icon("plus", "sm"), "Add"));
  const chip = (t, label, n) => h("button", { class: "gr-chip" + (GR.type === t ? " active" : ""), onclick: () => { GR.type = GR.type === t ? "" : t; renderGraph(); } },
    t ? icon(GR_ICON[t] || "hash", "sm") : null, `${label} ${n}`);
  const chips = h("div", { class: "gr-chips" }, chip("", "All", s.entities || 0),
    ...Object.entries(s.by_type || {}).sort((a, b) => b[1] - a[1]).map(([t, n]) => chip(t, GR_TYPE[t] || t, n)));
  const search = h("input", { class: "input", placeholder: "Search people, companies, facts…", value: GR.q });
  let timer; search.oninput = () => { clearTimeout(timer); timer = setTimeout(() => { GR.q = search.value; renderGraph(); }, 250); };
  const nodes = d.nodes || [];
  if (!GR.sel || !nodes.find(n => n.id === GR.sel)) GR.sel = nodes[0]?.id || null;
  const body = nodes.length
    ? h("div", { class: "br-grid" }, h("div", { class: "br-list", id: "grList" }, ...nodes.map(grItem)), h("div", { class: "br-detail", id: "grDetail" }))
    : h("div", { class: "empty", id: "grList" }, icon("share", "lg"), h("b", { text: GR.q || GR.type ? "Nothing matches" : "Your graph is empty" }),
        h("span", { text: "It fills as you use Argus: leads in the CRM, things you tell it, your notes, team reports and the sites agents browse. Press Sync, or Learn from chats." }));
  page.replaceChildren(h("div", { class: "page-inner" }, head,
    h("div", { class: "br-stats" }, grStat(s.entities || 0, "entities"), grStat(s.relations || 0, "connections"),
      grStat(s.last_sync ? ago(s.last_sync) : "never", "last sync")),
    h("div", { class: "gr-bar" }, search, chips), body));
  if (GR.sel) grShow(GR.sel);
}
function grStat(n, label) { return h("div", { class: "br-stat" }, h("b", { text: String(n) }), h("span", { text: label })); }

function grItem(n) {
  return h("button", { class: "br-item" + (n.id === GR.sel ? " active" : ""), onclick: (e) => {
      GR.sel = n.id; document.querySelectorAll("#grList .br-item").forEach(b => b.classList.toggle("active", b === e.currentTarget)); grShow(n.id); } },
    h("span", { class: "gr-ic" }, icon(GR_ICON[n.type] || "hash", "sm")),
    h("span", { class: "br-item-main" }, h("b", { text: n.name }),
      h("small", { class: "muted", text: `${(GR_ONE[n.type] || n.type)} · ${n.links} link${n.links === 1 ? "" : "s"}` })));
}

async function grShow(id) {
  const box = $("grDetail"); if (!box) return;
  const n = await api(`/api/graph/node/${encodeURIComponent(id)}`);
  if (n.error) { box.replaceChildren(h("p", { class: "muted", text: n.error })); return; }
  const props = Object.entries(n.props || {}).filter(([k]) => k !== "is_me");
  const rels = n.relations || [];
  const groups = {};
  for (const r of rels) (groups[r.dir === "out" ? r.rel : `${r.rel} (from)`] ||= []).push(r);
  box.replaceChildren(...[
    h("div", { class: "br-detail-head" },
      h("div", {}, h("h2", { class: "gr-title" }, icon(GR_ICON[n.type] || "hash"), n.name),
        h("small", { class: "muted", text: [GR_ONE[n.type] || n.type, n.aliases?.length ? "also " + n.aliases.slice(0, 4).join(", ") : "", n.edited ? "corrected by you" : ""].filter(Boolean).join(" · ") })),
      h("div", { class: "br-controls" },
        h("button", { class: "btn ghost", onclick: () => grEdit(n) }, icon("edit", "sm"), "Edit"),
        h("button", { class: "btn ghost", title: "Same thing as another entity? Fold it in", onclick: () => grMerge(n) }, icon("layers", "sm"), "Merge"),
        h("button", { class: "btn ghost", onclick: () => grLink(n) }, icon("share", "sm"), "Link"),
        n.id !== "me" ? h("button", { class: "btn ghost danger", onclick: () => grDelete(n) }, icon("trash", "sm"), "Delete") : null)),
    props.length ? h("div", { class: "gr-props" }, ...props.map(([k, v]) => h("div", {}, h("span", { class: "muted", text: k.replace(/_/g, " ") }), h("b", { text: v })))) : null,
    h("div", { id: "grEvidence" }),
    rels.length ? grMap(n.map, n.id) : null,
    h("div", { class: "section-title", text: rels.length ? `${rels.length} connection${rels.length === 1 ? "" : "s"}` : "No connections yet" }),
    ...Object.entries(groups).map(([rel, list]) => h("div", { class: "gr-group" }, h("div", { class: "gr-rel", text: rel.replace(/_/g, " ") }),
      ...list.map(r => h("div", { class: "gr-edge" },
        h("button", { class: "gr-link", onclick: () => { GR.sel = r.other; grShow(r.other); } }, icon(GR_ICON[r.other_type] || "hash", "sm"), r.other_name),
        r.note ? h("small", { class: "muted", text: r.note }) : null,
        h("small", { class: "muted gr-src", title: (r.sources || []).map(grSrcText).join("\n"), text: grSrcShort(r.sources) }),
        h("button", { class: "icon-btn", title: "Not true: remove this connection", onclick: async () => {
          if (!confirm(`Remove "${n.name} ${r.rel.replace(/_/g, " ")} ${r.other_name}"? It won't be added back by a sync.`)) return;
          await api(`/api/graph/edge?id=${encodeURIComponent(r.id)}`, { method: "DELETE" }); grShow(n.id); } }, icon("x2", "sm")))))),
    h("div", { class: "section-title", text: "Where this came from" }),
    h("div", { class: "gr-sources" }, ...(n.sources || []).slice().reverse().map(s => h("div", { class: "gr-source" + (s.untrusted ? " untrusted" : "") },
      h("b", { text: `${GR_SRC[s.kind] || s.kind}${s.by && s.by !== "owner" ? " · " + agentName(s.by) : ""}` }),
      h("small", { class: "muted", text: `${s.label || s.ref || ""} · ${ago(s.at)}` }),
      s.quote ? h("small", { class: "gr-quote", text: `“${s.quote}”` }) : null,
      s.untrusted ? h("small", { class: "muted", text: "From the web or an agent: check before relying on it." }) : null)))].filter(Boolean));
  grEvidence(n.id);
}
async function grEvidence(id) {
  const box = $("grEvidence"); if (!box) return;
  const d = await api("/api/evidence?subject=" + encodeURIComponent(id));
  if (!d.claims?.length || $("grEvidence") !== box) return;
  const conflicts = d.claims.filter(c => c.status === "conflict").length;
  box.replaceChildren(h("div", { class: "section-title row-title" }, h("span", { text: "Evidence" }), h("span", { class: "spacer" }),
      conflicts ? h("span", { class: "pilltag ask", text: `${conflicts} in conflict` }) : null),
    h("div", { class: "ap-claims" }, ...d.claims.slice(0, 30).map(c => apClaim(c, false))));
}
function grSrcShort(srcs) { const s = (srcs || [])[srcs.length - 1]; return s ? `${GR_SRC[s.kind] || s.kind}${srcs.length > 1 ? ` +${srcs.length - 1}` : ""}` : ""; }
function grSrcText(s) { return `${GR_SRC[s.kind] || s.kind}: ${s.label || s.ref} (${(s.at || "").slice(0, 10)})`; }

function svgEl(tag, attrs, ...kids) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {})) if (k.startsWith("on")) el.addEventListener(k.slice(2), v); else el.setAttribute(k, v);
  for (const kid of kids) if (kid) el.append(typeof kid === "string" ? document.createTextNode(kid) : kid);
  return el;
}
function grMap(map, center) {
  const W = 560, H = 300, cx = W / 2, cy = H / 2;
  const others = (map?.nodes || []).filter(n => n.id !== center).slice(0, 24);
  const pos = { [center]: [cx, cy] };
  others.forEach((n, i) => { const a = (i / Math.max(others.length, 1)) * Math.PI * 2 - Math.PI / 2; const r = others.length > 12 && i % 2 ? 95 : 125;
    pos[n.id] = [cx + Math.cos(a) * r * 1.7, cy + Math.sin(a) * r]; });
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "gr-map", role: "img", "aria-label": "Connections" });
  for (const e of map?.edges || []) { const a = pos[e.src], b = pos[e.dst]; if (!a || !b) continue;
    svg.append(svgEl("line", { x1: a[0], y1: a[1], x2: b[0], y2: b[1], class: "gr-map-edge" }, svgEl("title", {}, e.rel))); }
  for (const n of [{ id: center, ...(map.nodes.find(x => x.id === center) || {}) }, ...others]) { const p = pos[n.id]; if (!p) continue;
    const g = svgEl("g", { class: "gr-map-node t-" + n.type + (n.id === center ? " center" : ""), transform: `translate(${p[0]},${p[1]})`,
      onclick: () => { if (n.id !== center) { GR.sel = n.id; grShow(n.id); } } },
      svgEl("circle", { r: n.id === center ? 9 : 6 }), svgEl("text", { y: n.id === center ? -14 : -10, "text-anchor": "middle" }, (n.name || "").slice(0, 26)),
      svgEl("title", {}, `${n.name} (${n.type})`));
    svg.append(g); }
  return h("div", { class: "gr-map-box" }, svg);
}

function grTypeSelect(value) {
  return h("select", { class: "input" }, ...Object.keys(GR_TYPE).map(t => h("option", { value: t, selected: t === value, text: GR_ONE[t] })));
}
function grAdd() {
  modal((box, close) => {
    const name = h("input", { class: "input", placeholder: "e.g. Ada Lovelace, Acme Inc, Project Atlas" }); const type = grTypeSelect("person");
    box.append(h("h2", { text: "Add to your graph" }), h("div", { class: "field" }, h("label", { text: "Name" }), name), h("div", { class: "field" }, h("label", { text: "Kind" }), type),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"),
        h("button", { class: "btn primary", onclick: async () => { const r = await api("/api/graph/node", { method: "POST", body: { name: name.value.trim(), type: type.value } });
          if (r.error) return toast(r.error, true); close(); GR.sel = r.id; renderGraph(); } }, "Add")));
    setTimeout(() => name.focus(), 50);
  });
}
function grEdit(n) {
  modal((box, close) => {
    const name = h("input", { class: "input", value: n.name }); const type = grTypeSelect(n.type);
    const aliases = h("input", { class: "input", value: (n.aliases || []).join(", "), placeholder: "Other names, comma separated" });
    const props = h("textarea", { class: "input", rows: 5, placeholder: "email: ada@example.com\nrole: CTO" });
    props.value = Object.entries(n.props || {}).filter(([k]) => k !== "is_me").map(([k, v]) => `${k}: ${v}`).join("\n");
    box.append(h("h2", { text: "Correct this entity" }), h("p", { class: "muted", text: "Your corrections win: syncs won't overwrite them." }),
      h("div", { class: "field" }, h("label", { text: "Name" }), name), h("div", { class: "field" }, h("label", { text: "Kind" }), type),
      h("div", { class: "field" }, h("label", { text: "Also known as" }), aliases), h("div", { class: "field" }, h("label", { text: "Details (one per line, key: value)" }), props),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"),
        h("button", { class: "btn primary", onclick: async () => {
          const p = {}; if (n.props?.is_me) p.is_me = "yes";
          for (const line of props.value.split("\n")) { const i = line.indexOf(":"); if (i > 0) p[line.slice(0, i).trim()] = line.slice(i + 1).trim(); }
          const r = await api(`/api/graph/node/${encodeURIComponent(n.id)}`, { method: "PATCH", body: { name: name.value.trim(), type: type.value,
            aliases: aliases.value.split(",").map(s => s.trim()).filter(Boolean), props: p } });
          if (r.error) return toast(r.error, true); close(); renderGraph(); } }, "Save")));
  });
}
function grPicker(placeholder, onPick) {
  const input = h("input", { class: "input", placeholder }); const list = h("div", { class: "gr-pick" });
  let t; input.oninput = () => { clearTimeout(t); t = setTimeout(async () => {
    const d = await api(`/api/graph?q=${encodeURIComponent(input.value)}`);
    list.replaceChildren(...(d.nodes || []).slice(0, 8).map(x => h("button", { class: "gr-link", onclick: () => { input.value = x.name; input.dataset.id = x.id; list.replaceChildren(); onPick && onPick(x); } },
      icon(GR_ICON[x.type] || "hash", "sm"), `${x.name} · ${(GR_ONE[x.type] || x.type)}`))); }, 200); };
  return [input, list];
}
function grMerge(n) {
  modal((box, close) => {
    const [input, list] = grPicker("Search for the duplicate…");
    box.append(h("h2", { text: `Merge into ${n.name}` }), h("p", { class: "muted", text: "The other entity's names, details, connections and sources move here, and it disappears." }),
      h("div", { class: "field" }, input, list),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"),
        h("button", { class: "btn primary", onclick: async () => { if (!input.dataset.id) return toast("Pick one from the list", true);
          const r = await api("/api/graph/merge", { method: "POST", body: { keep: n.id, drop: input.dataset.id } });
          if (r.error) return toast(r.error, true); close(); GR.sel = r.id; renderGraph(); } }, "Merge")));
  });
}
function grLink(n) {
  modal((box, close) => {
    const rel = h("select", { class: "input" }, ...(GR.data?.relations || ["related_to"]).map(r => h("option", { value: r, text: r.replace(/_/g, " ") })));
    const [input, list] = grPicker("Who or what? (new names are added)"); const type = grTypeSelect("person");
    const note = h("input", { class: "input", placeholder: "Note (optional)" });
    box.append(h("h2", { text: `Connect ${n.name}` }), h("div", { class: "field" }, h("label", { text: "How" }), rel),
      h("div", { class: "field" }, h("label", { text: "To" }), input, list), h("div", { class: "field" }, h("label", { text: "Kind (if new)" }), type),
      h("div", { class: "field" }, note),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"),
        h("button", { class: "btn primary", onclick: async () => {
          const r = await api("/api/graph/link", { method: "POST", body: { src: n.id, rel: rel.value, dst: input.dataset.id || input.value.trim(), dst_type: type.value, note: note.value.trim() } });
          if (r.error) return toast(r.error, true); close(); grShow(n.id); } }, "Connect")));
  });
}
async function grDelete(n) {
  if (!confirm(`Delete "${n.name}" and its ${n.relations?.length || 0} connections? A later sync won't add it back.`)) return;
  const r = await api(`/api/graph/node/${encodeURIComponent(n.id)}`, { method: "DELETE" });
  if (r.error) return toast(r.error, true); GR.sel = null; renderGraph();
}
async function grSync() {
  toast("Syncing…"); const d = await api("/api/graph?sync=1");
  toast(`Graph: ${d.stats?.entities || 0} entities, ${d.stats?.relations || 0} connections`); renderGraph();
}
async function grLearn() {
  toast("Reading your recent chats…");
  const r = await api("/api/graph/learn", { method: "POST", body: {} });
  if (r.error) return toast(r.error, true);
  toast(r.chats ? `Learned ${r.entities} entities, ${r.relations} connections and ${r.facts} facts from ${r.chats} chats` : "No new chats to learn from");
  renderGraph();
}

window.renderGraph = renderGraph;
function grOpen(id) { GR.sel = id; GR.q = ""; GR.type = ""; showView("graph"); setTimeout(() => grShow(id), 400); }
window.grOpen = grOpen;
