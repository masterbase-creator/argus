// Argus sign-in page. Password or one-time link; on this computer, helpers to get in without hunting for either.
"use strict";
try {
  const t = (localStorage.getItem("argus-theme") || "").replace(/"/g, "");
  document.documentElement.dataset.theme = t || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
} catch (_) {}

const $ = (id) => document.getElementById(id);
const post = (url) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-Argus": "1" }, body: "{}" });

async function copy(text, btn) {
  try { await navigator.clipboard.writeText(text); } catch (_) {
    const ta = document.createElement("textarea"); ta.value = text; document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove();
  }
  const was = btn.textContent; btn.textContent = "Copied"; setTimeout(() => { btn.textContent = was; }, 1600);
}

fetch("/api/login/info").then(r => r.json()).then(i => {
  if (i.first_run) {
    $("title").textContent = "Welcome to Argus";
    $("subtitle").textContent = "First time here? Get your password with one click below, or open the link printed in your terminal.";
  }
  if (!i.local) return;  // remote access: only the password or the link, no helpers
  $("helpers").classList.remove("hidden");
  $("cmd").textContent = i.command;
  $("copyCmd").onclick = () => copy(i.command, $("copyCmd"));
  if (i.can_reveal) {
    $("revealBox").classList.remove("hidden");
    $("reveal").onclick = async () => {
      const r = await post("/api/login/reveal"); const d = await r.json();
      if (!r.ok) { $("helpMsg").textContent = d.error || "Not available."; return; }
      const pw = $("pw"); pw.value = d.password; pw.type = "text"; pw.focus();
      $("reveal").textContent = "Password filled in"; $("reveal").disabled = true;
      $("helpMsg").textContent = "Press Sign in. You'll choose your own password right after.";
    };
  }
  $("newLink").onclick = async () => {
    const r = await post("/api/login/link"); const d = await r.json();
    $("helpMsg").textContent = r.ok ? "A new one-time link is in the terminal where argus-web is running. Click it there." : (d.error || "Not available.");
  };
}).catch(() => {});

$("asMember").onclick = () => {
  const on = $("nameField").classList.toggle("hidden");
  $("asMember").textContent = on ? "I was invited to this Argus" : "I'm the owner";
  $("ownerUser").disabled = !on;
  (on ? $("pw") : $("name")).focus();
};
if (new URLSearchParams(location.search).get("expired")) $("expired").classList.remove("hidden");
$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = $("error"), go = $("go");
  err.classList.add("hidden"); go.disabled = true; go.textContent = "Signing in…";
  try {
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json", "X-Argus": "1" },
      body: JSON.stringify({ password: $("pw").value, name: $("nameField").classList.contains("hidden") ? "" : $("name").value }) });
    if (r.ok) { location.href = "/"; return; }
    err.textContent = (await r.json()).error || "Sign-in failed."; err.classList.remove("hidden");
  } catch (_) { err.textContent = "Can't reach Argus. Is argus-web running?"; err.classList.remove("hidden"); }
  go.disabled = false; go.textContent = "Sign in";
});
