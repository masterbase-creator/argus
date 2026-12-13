"""Shareable pages: a report (or a recipe's latest result) as a clean web page behind an unguessable link.

- A page lives at /p/<token>. Anyone with the link can read it; no one can guess it (32 random bytes). You can turn a
  page off, give it a new link (the old one stops working) or delete it at any time.
- A recipe's page keeps the same link and shows the newest result each time the recipe runs, with the dates of the
  runs before it: a weekly report you can bookmark or send once.
- The page is self-contained HTML: no scripts, no images or fonts from other sites (so opening it tells no one
  anything), served with a sandboxing Content-Security-Policy. Markdown is rendered with raw HTML switched off, so a
  report quoting a web page can't inject anything.
- Reachability: the link works for other people only when Argus is reachable from outside (started with a public
  address, e.g. behind Tailscale or a tunnel). On a desktop-only Argus, download the page (one .html file) and send that.
"""

from __future__ import annotations

import hashlib
import html
import secrets
from datetime import datetime

from . import skills

KEY = "pages"
HTML_KEY = "page_html_{}"
MAX_PAGES = 200
MAX_BODY = 200_000


class PageError(ValueError):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _data() -> dict:
    return skills.store().get(KEY, {}) or {}


def pages() -> list[dict]:
    return list(_data().get("items", []))


def get(pid: str) -> dict:
    p = next((x for x in pages() if x["id"] == pid), None)
    if not p:
        raise PageError("No such page.")
    return p


def _update(pid: str, fn) -> dict:
    out = {}

    def upd(d):
        for p in d.get("items", []):
            if p["id"] == pid:
                fn(p)
                out["p"] = dict(p)
                return
        raise PageError("No such page.")

    skills.store().update(KEY, upd, {})
    return out["p"]


def _token() -> str:
    return secrets.token_urlsafe(32)


def create(title: str, kind: str = "report", ref: str = "") -> dict:
    out = {}

    def add(d):
        items = d.setdefault("items", [])
        if len(items) >= MAX_PAGES:
            raise PageError(f"You have {MAX_PAGES} pages, the most Argus keeps. Delete some first.")
        p = {"id": secrets.token_hex(6), "token": _token(), "title": (title or "Report")[:160], "kind": kind,
             "ref": str(ref or ""), "enabled": True, "created": _now(), "updated": _now(), "views": 0}
        items.append(p)
        out["p"] = p

    skills.store().update(KEY, add, {})
    return out["p"]


def set_enabled(pid: str, on: bool) -> dict:
    return _update(pid, lambda p: p.update(enabled=bool(on)))


def new_link(pid: str) -> dict:
    return _update(pid, lambda p: p.update(token=_token(), views=0))


def delete(pid: str) -> None:
    get(pid)

    def upd(d):
        d["items"] = [x for x in d.get("items", []) if x["id"] != pid]

    skills.store().update(KEY, upd, {})
    from pathlib import Path

    (Path(skills.store().data_dir) / f"{HTML_KEY.format(pid)}.enc").unlink(missing_ok=True)


def by_token(token: str) -> dict | None:
    """The page for a link, if it exists and is on. Constant-time comparison; counts the view."""
    if not token or len(token) > 100:
        return None
    hit = None
    for p in pages():
        if secrets.compare_digest(p["token"].encode(), token.encode()):
            hit = p
    if not hit or not hit.get("enabled"):
        return None
    try:
        _update(hit["id"], lambda p: p.update(views=p.get("views", 0) + 1, last_view=_now()))
    except PageError:
        pass
    return hit


def html_of(pid: str) -> str:
    return skills.store().get(HTML_KEY.format(pid), "") or ""


def link(p: dict, base: str) -> str:
    return f"{base.rstrip('/')}/p/{p['token']}"


# --------------------------------------------------------------------------- rendering

def _md(text: str) -> str:
    from markdown_it import MarkdownIt

    md = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False}).enable("table").enable("strikethrough")
    default = md.renderer.rules.get("link_open")

    def link_open(tokens, idx, options, env):
        tokens[idx].attrSet("rel", "noopener noreferrer nofollow")
        tokens[idx].attrSet("target", "_blank")
        return default(tokens, idx, options, env) if default else md.renderer.renderToken(tokens, idx, options, env)

    md.renderer.rules["link_open"] = link_open

    def image(tokens, idx, options, env):  # never load images from elsewhere: show the alt text and the address
        t = tokens[idx]
        return f'<span class="img">[image: {html.escape(t.content or "")} {html.escape(t.attrGet("src") or "")}]</span>'

    md.renderer.rules["image"] = image
    return md.render(text or "")


CSS = """
:root { color-scheme: light dark; --fg: #1d1d24; --muted: #6b6b78; --line: #e6e6ee; --bg: #fbfbfd; --card: #fff; --accent: #5b4fe9; }
@media (prefers-color-scheme: dark) { :root { --fg: #ececf1; --muted: #a0a0ad; --line: #2c2c36; --bg: #141418; --card: #1b1b21; --accent: #9d95ff; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg); font: 16px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }
main { max-width: 780px; margin: 0 auto; padding: 40px 22px 60px; }
header { border-bottom: 1px solid var(--line); margin-bottom: 26px; padding-bottom: 14px; }
h1.title { font-size: 28px; line-height: 1.25; margin: 0 0 6px; }
.meta { color: var(--muted); font-size: 14px; }
article { background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: 24px 28px; overflow-wrap: anywhere; }
article h1, article h2, article h3 { line-height: 1.3; margin: 1.4em 0 .5em; } article > :first-child { margin-top: 0; }
article table { border-collapse: collapse; width: 100%; margin: 1em 0; font-size: 14px; display: block; overflow-x: auto; }
article th, article td { border: 1px solid var(--line); padding: 6px 10px; text-align: left; }
article pre { background: var(--bg); border: 1px solid var(--line); border-radius: 8px; padding: 12px; overflow-x: auto; font-size: 13px; }
article code { font-size: .92em; } a { color: var(--accent); } .img { color: var(--muted); font-size: 13px; }
blockquote { margin: 1em 0; padding: 0 1em; border-left: 3px solid var(--line); color: var(--muted); }
.history { margin-top: 26px; color: var(--muted); font-size: 14px; } .history ul { padding-left: 18px; }
footer { margin-top: 30px; color: var(--muted); font-size: 13px; text-align: center; }
.note { margin-top: 12px; font-size: 13px; color: var(--muted); }
"""


def render(title: str, body_md: str, *, subtitle: str = "", history: list[str] | None = None, note: str = "") -> str:
    hist = ""
    if history:
        hist = '<section class="history"><b>Earlier runs</b><ul>' + "".join(f"<li>{html.escape(h)}</li>" for h in history) + "</ul></section>"
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="robots" content="noindex, nofollow"><meta name="referrer" content="no-referrer">'
        f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body><main>"
        f'<header><h1 class="title">{html.escape(title)}</h1><div class="meta">{html.escape(subtitle)}</div></header>'
        f"<article>{_md(body_md[:MAX_BODY])}</article>{hist}"
        + (f'<p class="note">{html.escape(note)}</p>' if note else "")
        + '<footer>Made with Argus</footer></main></body></html>')


def save(pid: str, title: str, body_md: str, **kw) -> dict:
    doc = render(title, body_md, **kw)
    skills.store().put(HTML_KEY.format(pid), doc)
    return _update(pid, lambda p: p.update(title=title[:160], updated=_now(),
                                            sha=hashlib.sha256(doc.encode()).hexdigest()[:12]))


def publish(title: str, body_md: str, kind: str = "report", ref: str = "", **kw) -> dict:
    """A new page for one report. Returns the page."""
    if not (body_md or "").strip():
        raise PageError("There's nothing to put on the page.")
    p = create(title, kind, ref)
    return save(p["id"], title, body_md, **kw)


def for_ref(kind: str, ref) -> dict | None:
    return next((p for p in pages() if p["kind"] == kind and p["ref"] == str(ref)), None)


def publish_recipe_run(r: dict, run: dict) -> dict:
    """Update the recipe's page with this run's result (the link stays the same)."""
    p = for_ref("recipe", r["id"]) or create(r["title"], "recipe", r["id"])
    when = datetime.fromisoformat(run["finished"]).strftime("%A %d %B %Y, %H:%M") if run.get("finished") else ""
    earlier = [f"{(x.get('finished') or '')[:16].replace('T', ' ')} · {x.get('status')}" for x in (r.get("runs") or [])[1:8]]
    note = ("Parts of this report come from outside sources (web pages, email or apps)." if run.get("tainted") else "")
    return save(p["id"], r["title"], run.get("result") or "", subtitle=f"Updated {when}" if when else "",
                history=earlier, note=note)
