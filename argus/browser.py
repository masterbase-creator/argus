"""The browser tools Argus and your teammates use. They are clients of BIP, Argus' Browser Infrastructure Platform
(argus/bip/): one host process owns every browser and session, so chats, teammates and your scripts can share
signed-in sessions, hand them to each other, and be watched, paused and taken over from the Browser page.

How the AI sees a page: `browser_snapshot` lists every visible button, link, field and heading with a number, in
every frame and shadow DOM:

    Page: Pricing - Acme (https://acme.com/pricing)
    # Plans
    [1] link "Home" -> /
    [2] textbox "Email" value=""
    [3] button "Start free trial"

Actions take that number (`browser_click(ref=3)`) and answer with a fresh snapshot. `browser_observe` gives other
views (text, DOM, network, console, screenshot, combined). Each agent works in its own session; `browser_session`
lists, opens, switches, hands over, suspends, replays and closes them.

Safety (see SECURITY.md and bip/policy.py): pages are untrusted (fenced, they taint the conversation); only public
http(s) sites, checked for every request a page makes; your allowed/blocked/ask lists; consequential actions (buy,
pay, send, post, delete, submit, sign up...) and typing after untrusted content ask first; passwords and card
numbers are never typed. Sign in yourself with `argus browser login`. Unattended team runs decline anything that
would ask.
"""
from __future__ import annotations

import json
import time
import urllib.parse

from .bip import policy
from .bip.client import BIP
from .bip.engine import BipError
from .skills import _cfg, skill

_CUR: dict[str, str] = {}  # agent -> the session id it is working in (this process)


def _agent() -> str:
    return str(_cfg().get("team_agent") or "owner")


def _client(autostart: bool = True) -> BIP:
    return BIP(agent=_agent(), autostart=autostart)


def _sid(bip: BIP, create: bool = True) -> str | None:
    """The agent's current session (made on first use)."""
    agent = _agent()
    sid = _CUR.get(agent)
    if sid:
        try:
            if bip.session(sid)["status"] != "closed":
                return sid
        except BipError:
            pass
    s = bip.mine(create=create)
    if s:
        _CUR[agent] = s["id"]
        return s["id"]
    return None


def _act(action: str, **args) -> str:
    try:
        bip = _client()
        sid = _sid(bip)
        return bip.act(sid, action, **{k: v for k, v in args.items() if v is not None})["text"]
    except BipError as e:
        return str(e)


# --------------------------------------------------------------------------- approvals (security.decide asks this)

def looks_like_card(text: str) -> bool:
    return policy.looks_like_card(text)


def blocked_reason(url: str) -> str:
    return policy.blocked_reason(url, policy.cfg_of(_cfg()))


def review(tool: str, args_json: str, tainted: bool) -> tuple[str, str] | None:
    """Extra rules for browser actions: ("deny"|"ask", why), or None when the normal policy applies.
    Looks at the element the action targets in the agent's session. Never starts a browser or a host."""
    try:
        args = json.loads(args_json or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(args, dict):
        return None
    meta, host = None, "the page"
    if tool in ("browser_type", "browser_click", "browser_click_xy", "browser_press", "browser_select"):
        meta, host = _target(tool, args)
    return policy.review(tool, args, meta, host, tainted, policy.cfg_of(_cfg()))


def _target(tool: str, args: dict) -> tuple[dict | None, str]:
    try:
        bip = _client(autostart=False)
        if bip._read() is None:
            return None, "the page"
        sid = _sid(bip, create=False)
        if not sid:
            return None, "the page"
        info = bip.session(sid)
        host = urllib.parse.urlsplit(info.get("url") or "").hostname or "the page"
        if tool == "browser_click_xy":
            return bip.element_at(sid, float(args.get("x", 0)), float(args.get("y", 0))), host
        if tool == "browser_press":
            return bip.element_focused(sid), host
        ref = args.get("ref")
        return (bip.ref_meta(sid, int(ref)) if ref is not None else None), host
    except (BipError, ValueError, TypeError):
        return None, "the page"


# --------------------------------------------------------------------------- tools the AI uses

@skill
def browser_open(url: str, new_tab: bool = False) -> str:
    """Open a web page in Argus' real browser (JavaScript, logins you made, cookies) and return a numbered snapshot of it.
    Use this instead of fetch_url when you need to interact with a site, or when a page needs JavaScript.

    Args:
        url: public http(s) address; "https://" is added if missing
        new_tab: open it in a new tab instead of the current one
    """
    why = blocked_reason(url if "://" in url else "https://" + url.strip())
    if why:  # refuse before starting anything
        return f"browser_open blocked: {why}"
    return _act("open", url=url, new_tab=new_tab)


@skill
def browser_snapshot() -> str:
    """List what is on the current page now: headings and every visible link, button and field, each with a number
    to use in browser_click / browser_type / browser_select."""
    return _act("snapshot")


@skill
def browser_read(max_chars: int = 12000) -> str:
    """The main text of the current page as markdown (articles, results, tables), without menus and ads."""
    return _act("read", max_chars=max_chars)


@skill
def browser_observe(mode: str = "combined", max_chars: int = 12000) -> str:
    """Look at the current page in a particular way. Pick the cheapest view that answers your question.

    Args:
        mode: "accessibility" (numbered elements), "text" (main text), "dom" (cleaned HTML), "screenshot",
              "network" (recent requests and failures), "console" (errors and logs), or "combined"
              (elements plus console errors and failed requests)
        max_chars: limit for text and dom
    """
    return _act("observe", mode=mode, max_chars=max_chars)


@skill
def browser_click(ref: int) -> str:
    """Click element [ref] from the latest snapshot (a link, button, tab, checkbox...). Returns the page afterwards.

    Args:
        ref: the element's number from browser_snapshot
    """
    return _act("click", ref=ref)


@skill
def browser_type(ref: int, text: str, submit: bool = False) -> str:
    """Type text into field [ref] (replacing what's there). Returns the page afterwards.

    Args:
        ref: the field's number from browser_snapshot
        text: what to type
        submit: press Enter afterwards (e.g. to search)
    """
    if policy.looks_like_card(text):
        return "Not typed: Argus never types card numbers."
    return _act("type", ref=ref, text=text, submit=submit)


@skill
def browser_select(ref: int, option: str) -> str:
    """Choose an option in dropdown [ref] by its visible text. Returns the page afterwards.

    Args:
        ref: the dropdown's number from browser_snapshot
        option: the option's text, as listed in the snapshot
    """
    return _act("select", ref=ref, option=option)


@skill
def browser_press(key: str) -> str:
    """Press a key in the page: Enter, Escape, Tab, ArrowDown, PageDown, or a combination like Control+A.

    Args:
        key: the key name
    """
    return _act("press", key=key)


@skill
def browser_scroll(direction: str = "down", ref: int = 0) -> str:
    """Scroll the page (or bring element [ref] into view) and return the snapshot.

    Args:
        direction: "down", "up", "top" or "bottom"
        ref: optional element number to scroll to instead
    """
    return _act("scroll", direction=direction, ref=ref or None)


@skill
def browser_back() -> str:
    """Go back to the previous page."""
    return _act("back")


@skill
def browser_wait(seconds: float = 2, text: str = "") -> str:
    """Wait for the page: a number of seconds, or until some text appears (up to 30 s). Also how you wait while the
    owner has paused or taken over your browser. Returns the snapshot.

    Args:
        seconds: how long to wait (max 30; up to 60 while paused)
        text: optional text to wait for instead
    """
    return _act("wait", seconds=seconds, text=text or None)


@skill
def browser_tabs(switch_to: int = 0, close: int = 0) -> str:
    """List open tabs, switch to tab N, or close tab N.

    Args:
        switch_to: tab number to switch to (from this list), 0 to only list
        close: tab number to close, 0 for none
    """
    return _act("tabs", switch_to=switch_to, close=close)


@skill
def browser_screenshot(full_page: bool = False) -> str:
    """Take a screenshot of the current page with the element numbers drawn on it, and show it to the owner.
    Use it when the layout matters (charts, images, maps, canvas apps) or to check your work.

    Args:
        full_page: capture the whole page, not only the visible part
    """
    return _act("screenshot", full_page=full_page)


@skill
def browser_click_xy(x: float, y: float) -> str:
    """Click at a point (CSS pixels in the 1280x860 viewport), for maps, canvases and custom widgets that have no
    numbered element. Prefer browser_click(ref) when the element is in the snapshot.

    Args:
        x: horizontal position from the left
        y: vertical position from the top
    """
    return _act("click_xy", x=x, y=y)


@skill
def browser_session(action: str = "list", session: str = "", to: str = "", note: str = "", task: str = "",
                    profile: str = "default") -> str:
    """Manage your browser sessions (each is its own set of tabs and sign-ins).

    Args:
        action: "list"; "new" (a fresh session, optionally with task and profile); "use" (switch to session);
                "handoff" (give your current or the given session to teammate `to`, signed in, with a note);
                "suspend" (free its resources, keep its place); "close"; "replay" (re-run a session's recording in a
                new one, stopping before anything that needs the owner's OK); "events" (its recorded steps)
        session: a session id from the list (default: your current one)
        to: the teammate to hand over to
        note: what they should do next
        task: a label for a new session
        profile: saved sign-ins to start from ("default", or "" for none)
    """
    try:
        bip = _client()
        agent = _agent()
        if action == "list":
            rows = bip.sessions()
            if not rows:
                return "No browser sessions."
            return "\n".join(f"{'* ' if _CUR.get(agent) == r['id'] else '  '}{r['id']} {r['status']:<10} owner={r['owner']} "
                             f"holder={r['holder']} tabs={r['tabs']} {r['task'] or r['name']} - {r['url'][:100]}" for r in rows)
        if action == "new":
            s = bip.create(task=task, profile=profile)
            _CUR[agent] = s["id"]
            return f"New session {s['id']} (profile {s['profile'] or 'none'}). It's now your current session."
        sid = session or _sid(bip)
        if action == "use":
            info = bip.session(sid)
            _CUR[agent] = sid
            return f"Now using session {sid} ({info['status']}, {info['url'] or 'blank'})."
        if action == "handoff":
            if not to:
                return "Say who to hand it to (to=...)."
            bip.handoff(sid, to, note)
            _CUR.pop(agent, None)
            return f"Session {sid} handed to {to}. They continue with browser_session(action='use', session='{sid}')."
        if action == "suspend":
            bip.suspend(sid)
            return f"Session {sid} suspended; it resumes where it was on its next use."
        if action == "close":
            bip.close(sid)
            _CUR.pop(agent, None)
            return f"Session {sid} closed (its sign-ins were saved to its profile)."
        if action == "replay":
            return json.dumps(bip.replay(sid), indent=1)[:6000]
        if action == "events":
            ev = bip.events(sid)
            return "\n".join(f"{e.get('step')}. {e.get('action')} {json.dumps(e.get('args') or {})[:100]} "
                             f"{'ok' if e.get('ok') else 'FAILED ' + str(e.get('error', ''))[:80]} {e.get('ms', '')}ms "
                             f"{(e.get('url_after') or '')[:80]}" for e in ev[-60:])
        return "action must be list, new, use, handoff, suspend, close, replay or events"
    except BipError as e:
        return str(e)


@skill
def browser_close() -> str:
    """Close your browser session (your sign-ins stay saved in its profile)."""
    try:
        bip = _client(autostart=False)
        sid = _sid(bip, create=False) if bip._read() else None
        if not sid:
            return "No browser open."
        bip.close(sid)
        _CUR.pop(_agent(), None)
        return "Browser closed."
    except BipError as e:
        return str(e)


BROWSER_TOOLS = ["browser_open", "browser_snapshot", "browser_read", "browser_observe", "browser_click", "browser_type",
                 "browser_select", "browser_press", "browser_scroll", "browser_back", "browser_wait", "browser_tabs",
                 "browser_screenshot", "browser_click_xy", "browser_session", "browser_close"]


# --------------------------------------------------------------------------- for you: sign in, install, status

def login(url: str = "https://accounts.google.com", profile: str = "default") -> None:
    """Open a visible browser on an Argus profile so you sign in to sites yourself. Saved (encrypted) when you close
    the window or press Enter here."""
    import select
    import sys

    bip = BIP(agent="owner")
    s = bip.create(name=f"login-{profile}", profile=profile, headless=False, task="you signing in")
    if not blocked_reason(url):
        bip.act(s["id"], "open", url=url)
    print(f"A browser window is open (profile {profile!r}). Sign in to the sites you want Argus to use, then close the "
          "window, or press Enter here.", flush=True)
    while True:
        try:
            info = bip.session(s["id"])
        except BipError:
            break
        if info["tabs"] == 0 or info["status"] == "closed":
            break
        try:
            if sys.stdin.isatty() and select.select([sys.stdin], [], [], 1.0)[0]:
                sys.stdin.readline()
                break
        except (OSError, ValueError):  # Windows consoles can't select(): just poll
            time.sleep(1)
        else:
            if not sys.stdin.isatty():
                time.sleep(1)
    try:
        bip.close(s["id"], save_profile=True)
    except BipError:
        pass
    print("Saved. Argus can now use those sign-ins.", flush=True)


def install() -> int:
    """Download Playwright's Chromium (only needed when Chrome and Edge aren't installed)."""
    import subprocess
    import sys

    from . import runtime

    cmd = ([sys.executable, "--argus-playwright", "install", "chromium"] if runtime.FROZEN
           else [sys.executable, "-m", "playwright", "install", "chromium"])
    return subprocess.call(cmd)


def status() -> dict:
    try:
        import playwright  # noqa: F401
        installed = True
    except ImportError:
        installed = False
    out = {"installed": installed, "host": False}
    try:
        bip = BIP(autostart=False)
        conn = bip._read()
        if conn and bip._alive(conn):
            out.update(host=True, metrics=bip.metrics(), sessions=bip.sessions())
    except BipError:
        pass
    return out
