"use strict";
try {
  const t = (localStorage.getItem("argus-theme") || "").replace(/"/g, "");
  document.documentElement.dataset.theme = t || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
} catch (_) {}
fetch("/api/login/info").then(r => r.json()).then(i => {
  if (!i.first_run) return;
  document.getElementById("title").textContent = "Welcome to Argus";
  document.getElementById("subtitle").textContent = "Open the one-time link printed in your terminal. You'll choose your own password right after.";
}).catch(() => {});
if (new URLSearchParams(location.search).get("expired")) document.getElementById("expired").classList.remove("hidden");
document.getElementById("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = document.getElementById("error"), go = document.getElementById("go");
  err.classList.add("hidden"); go.disabled = true; go.textContent = "Signing in…";
  try {
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json", "X-Argus": "1" },
      body: JSON.stringify({ password: document.getElementById("pw").value }) });
    if (r.ok) { location.href = "/"; return; }
    err.textContent = (await r.json()).error || "Sign-in failed."; err.classList.remove("hidden");
  } catch (_) { err.textContent = "Can't reach Argus. Is argus-web running?"; err.classList.remove("hidden"); }
  go.disabled = false; go.textContent = "Sign in";
});
