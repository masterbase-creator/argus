"""Shared team mode: more people on one Argus, each with their own sign-in, chats and role.

Roles
- owner   You: the password Argus made (or you chose) at the start. Everything, including people and your own data.
- admin   Everything except changing the owner. Can approve outward actions and change settings and connections.
- member  Works with the team: private chats, gives teammates jobs, Board, Drive, goals and recipes. Can't change
          settings or connections. Approves outward actions only if you tick "can approve".
- viewer  Reads the Board, Drive, reports and pages. Nothing else.

Your personal side stays yours. Only the owner's chats use your profile, memory, notes, inbox, calendar, knowledge
graph, this computer's files, the desktop and the browser with your logins. Everyone else's chats run without them,
and their conversations are private to them (the owner doesn't read them either).

People join with a one-time invite link (valid 7 days) and choose their own password, stored as a scrypt hash.
Anything a role may not do is refused by the server, not just hidden in the app.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import time
from datetime import datetime

from . import skills

KEY = "web_users"
ROLES = ("owner", "admin", "member", "viewer")
INVITE_DAYS = 7
MIN_PASSWORD = 12
MAX_PEOPLE = 50
OWNER = {"id": "owner", "role": "owner", "can_approve": True}
NAME_RE = re.compile(r"^[\w .'@-]{2,40}$", re.UNICODE)


class PeopleError(ValueError):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _data() -> dict:
    return skills.store().get(KEY, {}) or {}


# --------------------------------------------------------------------------- passwords

def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def check_password(pw: str, stored: str) -> bool:
    try:
        _, salt, dk = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return secrets.compare_digest(got, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


def _check_new_password(pw: str) -> None:
    if len(pw or "") < MIN_PASSWORD:
        raise PeopleError(f"Use at least {MIN_PASSWORD} characters.")


# --------------------------------------------------------------------------- people

def owner() -> dict:
    name = ""
    try:
        name = (skills.personal().profile() or {}).get("name") or ""
    except Exception:  # noqa: BLE001
        pass
    return {**OWNER, "name": name or "Owner"}


def people() -> list[dict]:
    return [owner()] + [dict(u) for u in _data().get("items", [])]


def get(uid: str) -> dict | None:
    if uid == "owner":
        return owner()
    return next((dict(u) for u in _data().get("items", []) if u["id"] == uid), None)


def public(u: dict) -> dict:
    return {k: v for k, v in u.items() if k != "pw"}


def _update(uid: str, fn) -> dict:
    if uid == "owner":
        raise PeopleError("The owner can't be changed here.")
    out = {}

    def upd(d):
        for u in d.get("items", []):
            if u["id"] == uid:
                fn(u)
                out["u"] = dict(u)
                return
        raise PeopleError("No such person.")

    skills.store().update(KEY, upd, {})
    return out["u"]


def set_role(uid: str, role: str, can_approve: bool | None = None) -> dict:
    if role not in ROLES or role == "owner":
        raise PeopleError("Role is admin, member or viewer.")

    def fn(u):
        u["role"] = role
        if can_approve is not None:
            u["can_approve"] = bool(can_approve)
        if role == "admin":
            u["can_approve"] = True
        if role == "viewer":
            u["can_approve"] = False

    return _update(uid, fn)


def set_disabled(uid: str, off: bool) -> dict:
    return _update(uid, lambda u: u.update(disabled=bool(off)))


def set_password(uid: str, new: str, current: str | None = None) -> None:
    _check_new_password(new)

    def fn(u):
        if current is not None and not check_password(current, u.get("pw", "")):
            raise PeopleError("Current password is wrong.")
        u["pw"] = hash_password(new)
        u["sessions_from"] = time.time()  # signs out their other sessions

    _update(uid, fn)


def remove(uid: str) -> None:
    if uid == "owner":
        raise PeopleError("The owner can't be removed.")
    found = []

    def upd(d):
        found.extend(u for u in d.get("items", []) if u["id"] == uid)
        d["items"] = [u for u in d.get("items", []) if u["id"] != uid]

    skills.store().update(KEY, upd, {})
    if not found:
        raise PeopleError("No such person.")


def verify(name: str, password: str) -> dict | None:
    """A person signing in with their name and password. None if unknown, wrong or turned off."""
    key = (name or "").strip().lower()
    hit = next((u for u in _data().get("items", []) if u["name"].lower() == key), None)
    stored = hit.get("pw", "") if hit else hash_password("x" * MIN_PASSWORD)  # same work either way: no name probing
    ok = check_password(password or "", stored)
    if not hit or not ok or hit.get("disabled"):
        return None

    try:
        _update(hit["id"], lambda u: u.update(last_login=_now()))
    except PeopleError:
        pass
    return dict(hit)


def session_valid(uid: str, created: float) -> bool:
    if uid == "owner":
        return True
    u = get(uid)
    return bool(u and not u.get("disabled") and created >= u.get("sessions_from", 0))


# --------------------------------------------------------------------------- invites

def invite(role: str = "member", can_approve: bool = False, by: str = "owner", note: str = "") -> str:
    """A one-time invite token (the link is /invite?t=<token>)."""
    if role not in ("admin", "member", "viewer"):
        raise PeopleError("Role is admin, member or viewer.")
    if len(_data().get("items", [])) >= MAX_PEOPLE:
        raise PeopleError(f"Argus keeps up to {MAX_PEOPLE} people.")
    token = secrets.token_urlsafe(24)

    def add(d):
        now = time.time()
        d["invites"] = [i for i in d.get("invites", []) if i["expires"] > now]
        d["invites"].append({"id": secrets.token_hex(4), "hash": _h(token), "role": role,
                             "can_approve": bool(can_approve) or role == "admin", "by": by,
                             "note": (note or "")[:80], "created": _now(), "expires": now + INVITE_DAYS * 86400})

    skills.store().update(KEY, add, {})
    return token


def invites() -> list[dict]:
    now = time.time()
    return [{k: v for k, v in i.items() if k != "hash"} for i in _data().get("invites", []) if i["expires"] > now]


def revoke_invite(iid: str) -> None:
    def upd(d):
        d["invites"] = [i for i in d.get("invites", []) if i["id"] != iid]

    skills.store().update(KEY, upd, {})


def invite_info(token: str) -> dict | None:
    hit = next((i for i in _data().get("invites", []) if secrets.compare_digest(i["hash"], _h(token or ""))), None)
    if not hit or hit["expires"] < time.time():
        return None
    return {"role": hit["role"], "can_approve": hit["can_approve"], "note": hit.get("note", "")}


def accept(token: str, name: str, password: str) -> dict:
    """Use an invite: creates the person. Single use."""
    name = (name or "").strip()
    if not NAME_RE.match(name):
        raise PeopleError("Use 2 to 40 letters, numbers, spaces or . ' @ - for your name.")
    if name.lower() in ("owner", "admin", owner()["name"].lower()) or any(u["name"].lower() == name.lower() for u in people()):
        raise PeopleError("That name is taken. Pick another one.")
    _check_new_password(password)
    out = {}

    def use(d):
        now = time.time()
        inv = next((i for i in d.get("invites", []) if secrets.compare_digest(i["hash"], _h(token or ""))), None)
        if not inv or inv["expires"] < now:
            raise PeopleError("This invite has expired or was already used. Ask for a new one.")
        d["invites"] = [i for i in d["invites"] if i is not inv]
        u = {"id": "u" + secrets.token_hex(5), "name": name, "role": inv["role"], "can_approve": inv["can_approve"],
             "pw": hash_password(password), "created": _now(), "last_login": _now(), "invited_by": inv["by"], "disabled": False}
        d.setdefault("items", []).append(u)
        out["u"] = u

    skills.store().update(KEY, use, {})
    return dict(out["u"])


# --------------------------------------------------------------------------- what each role may do

# Paths a member may use (method, regex). Anything not listed is for the owner and admins only.
_ID = r"[A-Za-z0-9_.-]+"
MEMBER = [
    ("GET", r"/api/(state|pulse|board|team|team/mates|drive|goals|recipes|pages|leads|evidence|outbox|update|company|skills|watches)"),
    ("GET", rf"/api/(conversations|team/runs|goals|drive/upload|files|images)(/{_ID})*(\.ics)?"),
    ("GET", rf"/api/team/agents/{_ID}/thread"),
    ("GET", rf"/api/pages/{_ID}/download"),
    ("POST", r"/api/(chat|stop|approve|upload|feedback|logout|me/password|drive|goals|recipes|recipes/draft|leads)"),
    ("POST", rf"/api/team/agents/{_ID}/(thread|run|read)"),
    ("POST", rf"/api/goals/{_ID}/{_ID}"),
    ("POST", rf"/api/recipes/\d+/(run|stop)"),
    ("POST", rf"/api/evidence/(claim|claim/{_ID}|check|report/{_ID})"),
    ("PATCH", rf"/api/(conversations|leads|recipes)/{_ID}"),
    ("DELETE", rf"/api/conversations/{_ID}"),
]
APPROVER = [  # members with "can approve", on top of MEMBER
    ("POST", rf"/api/outbox/{_ID}/(approve|reject)"),
    ("POST", r"/api/pages"),
    ("POST", rf"/api/recipes/\d+/page"),
    ("PATCH", rf"/api/pages/{_ID}"),
    ("DELETE", rf"/api/pages/{_ID}"),
]
VIEWER = [
    ("GET", r"/api/(state|pulse|board|team|team/mates|drive|goals|recipes|pages|leads|evidence|update|conversations)"),
    ("GET", rf"/api/(team/runs|goals|drive/upload|files|images)(/{_ID})*"),
    ("GET", rf"/api/team/agents/{_ID}/thread"),
    ("GET", rf"/api/pages/{_ID}/download"),
    ("POST", r"/api/(logout|me/password)"),
]
OWNER_ONLY = [("POST", r"/api/password"), ("GET", r"/api/security/key"), ("POST", r"/api/security/key")]


def _match(rules, method: str, path: str) -> bool:
    return any(m == method and re.fullmatch(rx, path) for m, rx in rules)


def allowed(user: dict, method: str, path: str) -> bool:
    if not path.startswith("/api/") or method in ("HEAD", "OPTIONS"):
        return True
    method = "GET" if method == "HEAD" else method
    role = user.get("role")
    if role == "owner":
        return True
    if _match(OWNER_ONLY, method, path):
        return False
    if role == "admin":
        return True
    if path == "/api/me/password" or path == "/api/logout":
        return True
    if role == "member":
        return _match(MEMBER, method, path) or (bool(user.get("can_approve")) and _match(APPROVER, method, path))
    if role == "viewer":
        return _match(VIEWER, method, path)
    return False


# Tools that touch the owner's personal side: never in anyone else's chats.
PERSONAL_TOOLS = {"remember", "recall", "forget", "get_profile", "update_profile", "search_my_notes", "search_everything",
                  "run_shell", "read_file", "check_inbox", "read_email", "calendar_agenda", "briefing", "meeting_prep",
                  "graph_search", "graph_about", "graph_path", "graph_remember", "x_dms", "fb_messages", "ask_owner"}
PERSONAL_PREFIXES = ("browser_", "desktop_")


def chat_tools(all_tools: list[str]) -> list[str]:
    return [t for t in all_tools if t not in PERSONAL_TOOLS and not t.startswith(PERSONAL_PREFIXES)]
