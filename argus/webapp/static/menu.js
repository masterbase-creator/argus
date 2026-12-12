// Argus web app: your own sidebar menu. Show, hide and reorder the built-in pages, and add entries for your own
// purposes: a chat with Argus that has its own persona and instructions, a teammate, or one project's board.
"use strict";

const BUILTIN = {
  chat: { label: "Chat", icon: "message" },
  team: { label: "Team", icon: "users", extra: () => h("span", { class: "live-dot hidden", id: "teamLive", title: "A teammate is working" }) },
  board: { label: "Board", icon: "kanban" },
  approvals: { label: "Approvals", icon: "inbox", extra: () => h("span", { class: "count-badge hidden", id: "approvalCount", text: "0" }) },
  leads: { label: "Leads", icon: "target" },
  browser: { label: "Browser", icon: "globe" },
  graph: { label: "Graph", icon: "share" },
  autopilot: { label: "Autopilot", icon: "radar" },
  drive: { label: "Drive", icon: "file" },
  settings: { label: "Settings", icon: "sliders" },
};
const MENU_ICONS = ["message", "sparkles", "bulb", "book", "edit", "code", "chart", "globe", "mail", "megaphone", "microscope",
  "target", "wallet", "calendar", "users", "user", "kanban", "clipboard", "news", "heart", "shield", "terminal", "layers", "bookmark"]
  .filter(n => n in ICONS);
const KIND_LABEL = { chat: "Chat with Argus", mate: "Teammate", board: "Project board", view: "Built-in page" };

const MENU_SHOWN = ["chat", "team", "board", "approvals", "drive"];
function menuItems() { return (S.state && S.state.menu) || Object.keys(BUILTIN).map(id => ({ id, kind: "view", show: MENU_SHOWN.includes(id) })); }
function itemLabel(it) { return it.kind === "view" ? BUILTIN[it.id].label : it.label; }
function itemIcon(it) { return it.kind === "view" ? BUILTIN[it.id].icon : (it.icon || "message"); }

function renderNav() {
  const nav = $("sideNav"); const active = nav.querySelector(".nav-item.active")?.dataset.id;
  const keepBadge = { approvalCount: $("approvalCount")?.textContent, teamLive: $("teamLive") && !$("teamLive").classList.contains("hidden") };
  const btns = menuItems().filter(it => it.show).map(it => {
    const b = h("button", { class: "nav-item", "data-id": it.id, "data-view": it.kind === "view" ? it.id : "", title: it.kind === "chat" && it.prompt ? it.prompt.slice(0, 160) : null },
      h("span", { "data-icon": itemIcon(it) }), h("span", { class: "nav-label", text: itemLabel(it) }), it.kind === "view" && BUILTIN[it.id].extra ? BUILTIN[it.id].extra() : null);
    b.querySelector("[data-icon]").replaceWith(icon(itemIcon(it)));
    return b;
  });
  btns.push(h("button", { class: "nav-item nav-custom", title: "Choose what's in this menu", onclick: (e) => { e.stopPropagation(); openMenuEditor(); } },
    icon("sliders", "sm"), h("span", { class: "nav-label", text: "Customize menu" })));
  nav.replaceChildren(...btns);
  if (keepBadge.approvalCount && $("approvalCount")) { const c = $("approvalCount"); c.textContent = keepBadge.approvalCount; c.classList.toggle("hidden", keepBadge.approvalCount === "0"); }
  if (keepBadge.teamLive && $("teamLive")) $("teamLive").classList.remove("hidden");
  markNav(active);
}
function markNav(id) { document.querySelectorAll("#sideNav .nav-item").forEach(b => b.classList.toggle("active", !!id && b.dataset.id === id)); }

function openItem(it) {
  if (it.kind === "view") { if (it.id === "chat") { newChat(); } else showView(it.id); markNav(it.id); return; }
  if (it.kind === "mate") { openMate(it.agent); markNav(it.id); return; }
  if (it.kind === "board") { B.project = it.project || ""; store.set("boardProject", B.project); showView("board"); markNav(it.id); return; }
  if (it.kind === "chat") { startPurposeChat(it); markNav(it.id); }
}
function startPurposeChat(it) {
  newChat(); S.purpose = it.id;
  if (it.persona && S.state.personas.includes(it.persona)) { S.persona = it.persona; renderPersona(); }
  $("input").placeholder = `${it.label}: what do you need?`;
  $("greeting").textContent = it.label;
  if (it.prompt) $("welcomeSub").textContent = it.prompt.length > 180 ? it.prompt.slice(0, 180) + "…" : it.prompt;
}
$("sideNav").onclick = (e) => {
  const b = e.target.closest(".nav-item"); if (!b || b.classList.contains("nav-custom")) return;
  const it = menuItems().find(m => m.id === b.dataset.id); if (it) openItem(it);
};
window.renderNav = renderNav; window.menuShortcut = (n) => { const it = menuItems().filter(m => m.show)[n]; if (it) openItem(it); };

async function saveMenu(items) {
  const r = await api("/api/menu", { method: "POST", body: items === "reset" ? { reset: true } : { items } });
  if (r.error) { toast(r.error, true); return false; }
  S.state.menu = r.menu; renderNav(); return true;
}

async function openMenuEditor() {
  let items = menuItems().map(m => ({ ...m }));
  const [mates, board] = await Promise.all([api("/api/team/mates").catch(() => []), api("/api/board?limit=1").catch(() => ({}))]);
  const projects = (board && board.projects) || [];
  modal((box, close) => {
    const list = h("div", { class: "menu-edit" });
    const draw = () => list.replaceChildren(...items.map((it, i) => h("div", { class: "menu-row" + (it.show ? "" : " off") },
      h("button", { type: "button", class: "switch" + (it.show ? " on" : ""), role: "switch", "aria-checked": String(it.show),
        title: it.show ? "Shown. Click to hide" : "Hidden. Click to show", onclick: () => { it.show = !it.show; draw(); } }),
      icon(itemIcon(it), "sm"),
      h("div", { class: "menu-row-text" }, h("b", { text: itemLabel(it) }), h("small", { text: it.kind === "chat" && it.prompt ? it.prompt.slice(0, 80) : KIND_LABEL[it.kind] })),
      h("button", { class: "icon-btn", title: "Move up", disabled: i === 0, onclick: () => { [items[i - 1], items[i]] = [items[i], items[i - 1]]; draw(); } }, "↑"),
      h("button", { class: "icon-btn", title: "Move down", disabled: i === items.length - 1, onclick: () => { [items[i + 1], items[i]] = [items[i], items[i + 1]]; draw(); } }, "↓"),
      it.kind !== "view" ? h("button", { class: "icon-btn", title: "Edit", onclick: () => addForm(it) }, icon("edit", "sm")) : h("span", { class: "icon-btn-space" }),
      it.kind !== "view" ? h("button", { class: "icon-btn", title: "Remove", onclick: () => { items.splice(i, 1); draw(); } }, icon("trash", "sm")) : h("span", { class: "icon-btn-space" }))));

    const formBox = h("div", { class: "menu-add" });
    const addForm = (editing) => {
      const it = editing || { kind: "chat", icon: "sparkles", show: true };
      const kind = h("select", { class: "input", disabled: !!editing },
        ...["chat", "mate", "board"].map(k => h("option", { value: k, selected: it.kind === k, text: KIND_LABEL[k] })));
      const label = h("input", { class: "input", placeholder: "Name in the menu, e.g. Writing coach", maxlength: 40, value: it.label || "" });
      let chosenIcon = it.icon || "sparkles";
      const icons = h("div", { class: "icon-pick" });
      const drawIcons = () => icons.replaceChildren(...MENU_ICONS.map(n => h("button", { type: "button", class: "icon-btn" + (n === chosenIcon ? " active" : ""), title: n, onclick: () => { chosenIcon = n; drawIcons(); } }, icon(n, "sm"))));
      drawIcons();
      const persona = h("select", { class: "input" }, h("option", { value: "", text: "Current persona" }),
        ...S.state.personas.map(p => h("option", { value: p, selected: it.persona === p, text: p })));
      const prompt = h("textarea", { class: "input", rows: 4, maxlength: 2000, placeholder: "What is this chat for? Argus follows this in every chat you start here.\ne.g. Help me write LinkedIn posts in my voice. Short sentences, no hashtags." });
      prompt.value = it.prompt || "";
      const mate = h("select", { class: "input" }, ...mates.map(m => h("option", { value: m.id, selected: it.agent === m.id, text: m.title })));
      const proj = h("select", { class: "input" }, h("option", { value: "", text: "All projects" }),
        ...projects.map(p => h("option", { value: p.id, selected: it.project === p.id, text: p.name })));
      const fields = h("div");
      const drawFields = () => {
        const k = kind.value;
        fields.replaceChildren(
          h("div", { class: "field" }, h("label", { text: "Name" }), label),
          h("div", { class: "field" }, h("label", { text: "Icon" }), icons),
          ...(k === "chat" ? [h("div", { class: "field" }, h("label", { text: "Persona" }), persona), h("div", { class: "field" }, h("label", { text: "Instructions" }), prompt)]
            : k === "mate" ? [h("div", { class: "field" }, h("label", { text: "Teammate" }), mates.length ? mate : h("p", { class: "hint", text: "No teammates yet." }))]
            : [h("div", { class: "field" }, h("label", { text: "Project" }), proj)]));
        if (!label.value && k === "mate" && mates.length) label.placeholder = mates[0].title;
      };
      kind.onchange = drawFields; drawFields();
      formBox.replaceChildren(h("h3", { text: editing ? "Edit entry" : "Add an entry" }),
        h("div", { class: "field" }, h("label", { text: "Type" }), kind), fields,
        h("div", { class: "modal-actions" },
          h("button", { class: "btn ghost", type: "button", onclick: () => formBox.replaceChildren(addBtn), text: "Cancel" }),
          h("button", { class: "btn primary", type: "button", onclick: () => {
            const k = kind.value; const e = editing || { id: "c_" + Math.random().toString(36).slice(2, 10), show: true };
            Object.assign(e, { kind: k, icon: chosenIcon });
            if (k === "chat") Object.assign(e, { persona: persona.value, prompt: prompt.value.trim() });
            if (k === "mate") { e.agent = mate.value; if (!mate.value) return toast("Pick a teammate", true); }
            if (k === "board") e.project = proj.value;
            e.label = label.value.trim() || (k === "mate" ? mates.find(m => m.id === mate.value)?.title : k === "board" ? (projects.find(p => p.id === proj.value)?.name || "All projects") : "") || "";
            if (!e.label) return toast("Give it a name", true);
            if (!editing) items.push(e);
            formBox.replaceChildren(addBtn); draw();
          }, text: editing ? "Done" : "Add" })));
      label.focus();
    };
    const addBtn = h("button", { class: "btn", type: "button", onclick: () => addForm() }, icon("plus", "sm"), "Add an entry");
    formBox.append(addBtn);
    draw();
    box.classList.add("wide");
    box.append(h("h2", { text: "Customize menu" }),
      h("p", { class: "sub", text: "Make Argus fit how you work. Hide what you don't use, put first what you use most, and add your own: a chat with Argus for one purpose, a teammate, or one project's board." }),
      list, formBox,
      h("div", { class: "modal-actions" },
        h("button", { class: "btn ghost", type: "button", onclick: async () => { if (await saveMenu("reset")) { toast("Menu reset"); close(); } }, text: "Reset to default" }),
        h("button", { class: "btn primary", type: "button", onclick: async () => { if (await saveMenu(items)) { toast("Menu saved"); close(); } }, text: "Save menu" })));
  });
}
window.markNav = markNav;
if (S.state) renderNav();
