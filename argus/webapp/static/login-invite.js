// Argus invite page: someone the owner invited picks a name and password, then lands in the app.
"use strict";
try {
  const t = (localStorage.getItem("argus-theme") || "").replace(/"/g, "");
  document.documentElement.dataset.theme = t || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
} catch (_) {}
const $ = (id) => document.getElementById(id);
const token = new URLSearchParams(location.search).get("t") || "";
history.replaceState(null, "", "/invite");  // keep the token out of the history and screenshots
const ROLE = { admin: "You'll be an admin: you can change settings and approve what the team sends out.",
  member: "You'll be a member: your own private chats, and you can give the teammates jobs, use the Board, Drive, goals and recipes.",
  viewer: "You'll be a viewer: you can read the Board, Drive, reports and pages." };

fetch("/api/invite/info?t=" + encodeURIComponent(token)).then(async r => {
  const d = await r.json();
  if (!r.ok) { $("bad").textContent = d.error; $("bad").classList.remove("hidden"); $("form").classList.add("hidden"); return; }
  if (d.team) $("title").textContent = `Join ${d.team} on Argus`;
  $("roleText").textContent = ROLE[d.role] + (d.role === "member" && d.can_approve ? " You can also approve what the team sends out." : "")
    + " The owner's personal memory, inbox and calendar stay private to them; your chats are private to you.";
}).catch(() => {});

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = $("error"), go = $("go");
  err.classList.add("hidden"); go.disabled = true; go.textContent = "Joining…";
  try {
    const r = await fetch("/api/invite/accept", { method: "POST", headers: { "Content-Type": "application/json", "X-Argus": "1" },
      body: JSON.stringify({ token, name: $("name").value, password: $("pw").value }) });
    if (r.ok) { location.href = "/"; return; }
    err.textContent = (await r.json()).error || "Couldn't join."; err.classList.remove("hidden");
  } catch (_) { err.textContent = "Can't reach Argus."; err.classList.remove("hidden"); }
  go.disabled = false; go.textContent = "Join";
});
