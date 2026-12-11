"""A real browser that Argus (and your teammates) can operate: open pages, read them, click, type, scroll, use tabs,
take screenshots and download files. Driven by Playwright, using the Chrome or Edge already on your computer (or
Playwright's Chromium).

How the AI sees a page: `browser_snapshot` lists every visible button, link, field and heading with a number, in
every frame and shadow DOM, like this:

    Page: Pricing - Acme (https://acme.com/pricing)
    # Plans
    [1] link "Home" -> /
    [2] textbox "Email" value=""
    [3] button "Start free trial"

Actions take that number (`browser_click(ref=3)`) and answer with a fresh snapshot, so the model always acts on
what is really there. `browser_screenshot` saves an image with the numbers drawn on the page, for models that can see.

Safety (see SECURITY.md):
- Pages are untrusted: everything read from them is fenced, and the conversation counts as tainted.
- Only public http(s) sites: requests to your router, localhost, the cloud metadata service or other private
  addresses are blocked for every request the page makes, not only the first.
- Consequential actions ask you first: buttons like Buy, Pay, Send, Post, Delete, Submit, Sign up; pressing Enter or
  submitting a form that isn't a search; typing into a page after reading untrusted content (except search boxes).
- Never: typing into password fields or typing card numbers. Sign in yourself with "argus browser login", which
  opens a visible window; Argus keeps that session in its own profile, separate from your everyday browser.
- In unattended team runs, consequential actions are declined: teammates report what they would do instead.
"""
from __future__ import annotations

import atexit
import functools
import json
import queue
import re
import threading
import time
import urllib.parse
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path

from . import security
from .skills import _cfg, _clip, skill

# --------------------------------------------------------------------------- the browser thread
# Playwright's sync API must be used from one thread. Every call is handed to this thread and waited for.

_Q: "queue.Queue[tuple]" = queue.Queue()
_THREAD: threading.Thread | None = None
_LOCK = threading.Lock()
S: dict = {"pw": None, "ctx": None, "page": None, "refs": {}, "headless": True, "downloads": [], "engine": ""}
CALL_TIMEOUT = 120

CONSEQUENTIAL = re.compile(
    r"\b(buy|purchase|pay|order|checkout|check out|place order|subscribe|donate|transfer|send|submit|post|publish|"
    r"tweet|reply|comment|delete|remove|erase|confirm|sign ?up|register|create account|book|reserve|apply|upload|"
    r"share|invite|accept|agree|unsubscribe|cancel|withdraw|deposit|sell|bid|add to cart|add to bag|save changes|"
    r"update|follow|like|vote|install|authorize|allow|grant)\b", re.I)
SEARCHY = re.compile(r"\b(search|find|look ?up|go|filter|query|zoek|suche|buscar|rechercher)\b", re.I)


def _shutdown() -> None:
    if S["ctx"] is not None and _THREAD is not None and _THREAD.is_alive():
        try:
            _run(_stop)
        except Exception:
            pass


atexit.register(_shutdown)  # never leave a Chrome holding Argus' profile


def _worker() -> None:
    while True:
        fn, args, kw, fut = _Q.get()
        if fn is None:
            return
        try:
            fut.set_result(fn(*args, **kw))
        except BaseException as e:  # noqa: BLE001 - handed back to the caller
            fut.set_exception(e)


def _run(fn, *args, **kw):
    global _THREAD
    with _LOCK:
        if _THREAD is None or not _THREAD.is_alive():
            _THREAD = threading.Thread(target=_worker, name="argus-browser", daemon=True)
            _THREAD.start()
    fut: Future = Future()
    _Q.put((fn, args, kw, fut))
    return fut.result(timeout=CALL_TIMEOUT)


# --------------------------------------------------------------------------- network guard

_HOSTS: dict[str, tuple[float, str]] = {}  # host -> (checked_at, "" or why it's blocked)


def blocked_reason(url: str) -> str:
    """"" if the browser may load url, else why not. Public http(s) only; private and local addresses never."""
    p = urllib.parse.urlsplit(url)
    scheme = p.scheme.lower()
    if scheme in ("data", "blob", "about"):
        return ""
    if scheme not in ("http", "https", "ws", "wss"):
        return f"scheme {scheme!r} is not allowed"
    host = (p.hostname or "").lower()
    hit = _HOSTS.get(host)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    try:
        security.check_url(urllib.parse.urlunsplit(("https" if scheme in ("https", "wss") else "http",) + tuple(p)[1:]))
        why = ""
    except security.SecurityError as e:
        why = str(e)
    _HOSTS[host] = (time.time(), why)
    return why


def _route(route) -> None:
    why = blocked_reason(route.request.url)
    if why:
        route.abort("blockedbyclient")
    else:
        route.continue_()


# --------------------------------------------------------------------------- launching

def _dirs() -> tuple[Path, Path]:
    data = Path(_cfg()["data_dir"])
    prof = data / "browser" / "profile"
    prof.mkdir(parents=True, exist_ok=True)
    try:
        (data / "browser").chmod(0o700)
    except OSError:
        pass
    dl = data / "workspace" / "downloads"
    dl.mkdir(parents=True, exist_ok=True)
    return prof, dl


def _channels() -> list[str | None]:
    want = (_cfg().get("browser_channel") or "auto").lower()
    if want == "chromium":
        return [None]
    if want != "auto":
        return [want]
    return ["chrome", "msedge", None]


def _start(headless: bool) -> None:
    if S["ctx"] is not None and S["headless"] == headless:
        return
    _stop()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("Playwright isn't installed. Run: pip install playwright") from None
    prof, dl = _dirs()
    pw = sync_playwright().start()
    errors: list[str] = []
    full: list[str] = []
    for channel in _channels():
        try:
            ctx = pw.chromium.launch_persistent_context(
                str(prof), channel=channel, headless=headless, viewport={"width": 1280, "height": 860},
                accept_downloads=True, downloads_path=str(dl), locale="en-US",
                args=["--disable-blink-features=AutomationControlled", "--no-first-run", "--no-default-browser-check"],
                ignore_default_args=["--enable-automation"])
            S["engine"] = channel or "chromium"
            break
        except Exception as e:  # that browser isn't installed or couldn't start; try the next
            errors.append(f"{channel or 'chromium'}: {str(e).strip().splitlines()[0][:160]}")
            full.append(f"--- {channel or 'chromium'}\n{e}")
    else:
        pw.stop()
        try:  # the whole story, for `argus doctor` and bug reports
            import os as _os

            (prof.parent / "launch-error.log").write_text(
                f"{datetime.now():%Y-%m-%d %H:%M:%S}\nTMPDIR={_os.environ.get('TMPDIR')} HOME={_os.environ.get('HOME')}\n"
                + "\n".join(full)[:20000])
        except OSError:
            pass
        joined = " | ".join(errors)
        if any(k in joined.lower() for k in ("singleton", "profile", "already in use", "process_singleton")):
            raise RuntimeError("Argus' browser profile is in use by another Argus window or process. Close it "
                               f"(or run browser_close there) and try again. ({joined})")
        raise RuntimeError("Couldn't start a browser. Install Google Chrome, or run `argus browser install` to "
                           f"download Chromium. Details: {joined}")
    ctx.route("**/*", _route)
    ctx.set_default_timeout(15000)
    ctx.on("page", _watch)
    for pg in ctx.pages:
        _watch(pg)
    S.update(pw=pw, ctx=ctx, headless=headless, page=ctx.pages[0] if ctx.pages else ctx.new_page(), refs={})


def _watch(page) -> None:
    def on_download(d):
        try:
            _, dl = _dirs()
            name = re.sub(r"[^\w.\- ]", "_", d.suggested_filename)[:120] or "download"
            dest = dl / name
            d.save_as(str(dest))
            S["downloads"].append(str(dest))
        except Exception:
            pass

    page.on("download", on_download)
    page.on("dialog", lambda dl: dl.dismiss())  # alerts and confirms never block the agent


def _stop() -> None:
    for key in ("ctx", "pw"):
        try:
            if S[key] is not None:
                (S[key].close if key == "ctx" else S[key].stop)()
        except Exception:
            pass
    S.update(pw=None, ctx=None, page=None, refs={})


def _page():
    _start(bool(_cfg().get("browser_headless", True)) if S["ctx"] is None else S["headless"])
    pg = S["page"]
    if pg is None or pg.is_closed():
        pages = [p for p in S["ctx"].pages if not p.is_closed()]
        pg = S["page"] = pages[-1] if pages else S["ctx"].new_page()
    return pg


def _settle(pg, ms: int = 3000) -> None:
    try:
        pg.wait_for_load_state("domcontentloaded", timeout=ms)
        pg.wait_for_load_state("networkidle", timeout=ms)
    except Exception:
        pass


# --------------------------------------------------------------------------- reading a page

_SNAPSHOT_JS = r"""
([start, limit]) => {
  const INTER = 'a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],[role=tab],' +
    '[role=menuitem],[role=option],[role=checkbox],[role=radio],[role=switch],[role=combobox],[role=textbox],' +
    '[role=searchbox],[role=slider],[contenteditable=""],[contenteditable=true],[onclick],[tabindex]:not([tabindex="-1"])';
  const roots = [document];
  for (let i = 0; i < roots.length; i++)
    for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
  const visible = el => { const r = el.getBoundingClientRect(); if (r.width < 1 || r.height < 1) return false;
    const s = getComputedStyle(el); return s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
  const inView = el => { const r = el.getBoundingClientRect(); return r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth; };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const nameOf = el => clean(el.getAttribute('aria-label') || (el.getAttribute('aria-labelledby') &&
      document.getElementById(el.getAttribute('aria-labelledby'))?.innerText) || (el.labels && el.labels[0]?.innerText) ||
      el.getAttribute('alt') || el.getAttribute('title') || el.innerText || el.getAttribute('placeholder') ||
      el.getAttribute('name') || (el.tagName === 'INPUT' && ['submit','button'].includes(el.type) ? el.value : '') ||
      el.querySelector?.('img[alt]')?.getAttribute('alt') || '').slice(0, 100);
  const roleOf = el => { const r = el.getAttribute('role'); if (r) return r; const t = el.tagName.toLowerCase();
    if (t === 'a') return 'link'; if (t === 'button' || t === 'summary') return 'button'; if (t === 'select') return 'combobox';
    if (t === 'textarea') return 'textbox'; if (el.isContentEditable) return 'textbox';
    if (t === 'input') { const ty = (el.type || 'text').toLowerCase();
      if (['button','submit','reset','image'].includes(ty)) return 'button'; if (ty === 'checkbox') return 'checkbox';
      if (ty === 'radio') return 'radio'; if (ty === 'range') return 'slider'; if (ty === 'search') return 'searchbox';
      if (ty === 'file') return 'file'; return 'textbox'; }
    return 'clickable'; };
  // 1. candidates in page order. A label stands in for a checkbox or radio that the site hid and styled.
  const cands = [];
  for (const root of roots) {
    for (let el of root.querySelectorAll(INTER + ',label,h1,h2,h3')) {
      const tag = el.tagName;
      if (tag === 'LABEL') {
        const c = el.control;
        if (!c || visible(c) || !['checkbox','radio'].includes((c.type || '').toLowerCase()) || !visible(el)) continue;
        cands.push({el: c, label: el, heading: false}); continue;
      }
      if (!visible(el)) continue;
      if (/^H[1-3]$/.test(tag)) { if (!el.closest('a,button')) cands.push({el, heading: true}); continue; }
      if (el.parentElement && el.parentElement.closest('a[href],button') && !['INPUT','SELECT','TEXTAREA'].includes(tag)) continue;
      cands.push({el, heading: false});
    }
  }
  // 2. too many? keep what's on screen and nearby (one screen up, two down), in page order
  const total = cands.filter(c => !c.heading).length;
  let keep = cands;
  if (total > limit) {
    const near = c => { const r = (c.label || c.el).getBoundingClientRect(); return r.bottom > -innerHeight && r.top < innerHeight * 3; };
    keep = cands.filter(near);
  }
  const lines = [], info = {}; let n = start;
  for (const c of keep) {
      const el = c.el, tag = el.tagName;
      if (c.heading) { lines.push('#'.repeat(+tag[1]) + ' ' + clean(el.innerText).slice(0, 120)); continue; }
      if (n - start >= limit) break;
      n++;
      (c.label || el).setAttribute('data-argus-ref', String(n));
      const role = roleOf(el), nm = c.label ? clean(c.label.innerText).slice(0, 100) : nameOf(el), form = el.form || el.closest('form');
      const ty = (el.type || '').toLowerCase();
      let line = `[${n}] ${role} "${nm}"`;
      if (role === 'link') { const h = el.getAttribute('href') || ''; if (h && !h.startsWith('javascript')) line += ' -> ' + h.slice(0, 80); }
      if (['INPUT','TEXTAREA','SELECT'].includes(tag) || el.isContentEditable) {
        if (ty === 'password') line += ' (password field)';
        else if (['checkbox','radio'].includes(ty)) line += el.checked ? ' [checked]' : ' [ ]';
        else if (tag === 'SELECT') line += ' value="' + clean(el.selectedOptions[0]?.text) + '" options=' +
          JSON.stringify([...el.options].slice(0, 15).map(o => clean(o.text)));
        else line += ' value="' + clean(el.value ?? el.innerText).slice(0, 60) + '"';
      }
      if (el.disabled || el.getAttribute('aria-disabled') === 'true') line += ' (disabled)';
      if (!inView(c.label || el)) line += ' (scroll to see)';
      lines.push(line);
      info[n] = {role, name: nm, type: ty, tag, password: ty === 'password',
                 inForm: !!form, formSearch: !!(form && (form.getAttribute('role') === 'search' ||
                   /search/i.test((form.action || '') + ' ' + (form.id || '') + ' ' + (form.className || '')))),
                 search: role === 'searchbox' || /search|query|\bq\b/i.test((el.name || '') + ' ' + (el.id || '') + ' ' + nm)};
  }
  return {lines, info, next: n, total, scroll: [Math.round(scrollY), Math.round(document.documentElement.scrollHeight - innerHeight)]};
}
"""


def _snapshot(pg, limit: int = 220) -> str:
    _settle(pg, 2000)
    S["refs"], out, n = {}, [], 0
    total = 0
    scroll = [0, 0]
    for i, fr in enumerate(pg.frames):
        if i and (fr.is_detached() or blocked_reason(fr.url or "about:blank")):
            continue
        try:
            r = fr.evaluate(_SNAPSHOT_JS, [n, max(0, limit - n)])
        except Exception:
            continue
        if i == 0:
            scroll = r["scroll"]
        elif r["lines"]:
            out.append(f"--- inside frame {urllib.parse.urlsplit(fr.url).hostname or ''} ---")
        out += r["lines"]
        total += r["total"]
        for k, v in r["info"].items():
            S["refs"][int(k)] = {**v, "frame": i}
        n = r["next"]
    head = [f"Page: {pg.title()[:120]} ({pg.url[:200]})",
            f"Scrolled {scroll[0]}px of {max(scroll[1], 0)}px." + (" More below: browser_scroll(direction='down')." if scroll[0] < scroll[1] - 5 else "")]
    if total > n:
        head.append(f"Showing {n} of {total} elements; scroll to see others.")
    if S["downloads"]:
        head.append("Downloaded: " + ", ".join(Path(d).name for d in S["downloads"][-5:]) + " (in your workspace/downloads)")
    tabs = [p for p in S["ctx"].pages if not p.is_closed()]
    if len(tabs) > 1:
        head.append(f"{len(tabs)} tabs open (browser_tabs to list or switch).")
    return "\n".join(head + out)


def _locator(ref: int):
    pg = _page()
    meta = S["refs"].get(int(ref))
    if not meta:
        raise LookupError(f"No element [{ref}] on the current page. Take a fresh browser_snapshot and use its numbers.")
    frames = pg.frames
    fr = frames[meta["frame"]] if meta["frame"] < len(frames) else pg.main_frame
    return fr.locator(f'[data-argus-ref="{int(ref)}"]').first, meta


# --------------------------------------------------------------------------- approvals (security.decide asks this)

def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for d in reversed(digits):
        k = int(d) * (2 if alt else 1)
        total += k - 9 if k > 9 else k
        alt = not alt
    return total % 10 == 0


def looks_like_card(text: str) -> bool:
    for m in re.finditer(r"(?:\d[ -]?){13,19}", text or ""):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return True
    return False


def review(tool: str, args_json: str, tainted: bool) -> tuple[str, str] | None:
    """Extra rules for browser actions: ("deny"|"ask", why), or None when the normal policy applies."""
    try:
        args = json.loads(args_json or "{}")
    except json.JSONDecodeError:
        return None
    if tool == "browser_type":
        text = str(args.get("text", ""))
        if looks_like_card(text):
            return "deny", "Argus never types card numbers into websites. Enter payment details yourself."
        meta = S["refs"].get(_int(args.get("ref")))
        if meta and meta.get("password"):
            return "deny", "Argus never types passwords. Sign in yourself: `argus browser login` opens a window for you."
        search = bool(meta and (meta.get("search") or meta.get("formSearch")))
        if args.get("submit") and not search:
            return "ask", f"submit a form on {_host()} by pressing Enter after typing"
        if tainted and not search:
            return "ask", f"type {text[:60]!r} into {_describe(meta)} on {_host()} after reading untrusted content"
        return None
    if tool == "browser_click":
        meta = S["refs"].get(_int(args.get("ref")))
        return _consequential(meta)
    if tool == "browser_click_xy":
        try:
            meta = _run(_meta_at, float(args.get("x", 0)), float(args.get("y", 0)))
        except Exception:
            meta = None
        return _consequential(meta) if meta else ("ask", f"click at ({args.get('x')}, {args.get('y')}) on {_host()}")
    if tool == "browser_press" and str(args.get("key", "")).lower() in ("enter", "return", "numpadenter"):
        try:
            meta = _run(_meta_focused)
        except Exception:
            meta = None
        if meta and (meta.get("search") or meta.get("formSearch") or not meta.get("inForm")):
            return None
        return "ask", f"press Enter in {_describe(meta)} on {_host()} (may submit a form)"
    if tool == "browser_select":
        return None
    return None


def _consequential(meta: dict | None) -> tuple[str, str] | None:
    if not meta:
        return None
    name = meta.get("name", "")
    if meta.get("role") in ("button", "clickable", "menuitem", "link", "option") and CONSEQUENTIAL.search(name) and not SEARCHY.fullmatch(name.strip()):
        return "ask", f"click {_describe(meta)} on {_host()}"
    if meta.get("type") == "submit" and meta.get("inForm") and not (meta.get("formSearch") or SEARCHY.search(name)):
        return "ask", f"submit a form on {_host()} with {_describe(meta)}"
    return None


def _describe(meta: dict | None) -> str:
    return f'{meta.get("role", "element")} "{meta.get("name", "")[:60]}"' if meta else "a field"


def _host() -> str:
    try:
        return urllib.parse.urlsplit(S["page"].url).hostname or "the page"
    except Exception:
        return "the page"


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return -1


_META_JS = r"""(el) => { if (!el) return null; const t = (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\s+/g,' ').trim().slice(0,100);
  const f = el.form || el.closest('form'); const ty = (el.type || '').toLowerCase();
  const role = el.getAttribute('role') || ({A:'link',BUTTON:'button',INPUT:['submit','button'].includes(ty)?'button':'textbox',SELECT:'combobox',TEXTAREA:'textbox'}[el.tagName] || 'clickable');
  return {role, name: t, type: ty, inForm: !!f, password: ty === 'password',
          formSearch: !!(f && (f.getAttribute('role') === 'search' || /search/i.test((f.action||'') + ' ' + (f.id||'')))),
          search: ty === 'search' || /search|query|\bq\b/i.test((el.name||'') + ' ' + (el.id||'') + ' ' + (el.placeholder||''))}; }"""


def _meta_at(x: float, y: float):
    if S["ctx"] is None or S["page"] is None:  # never start a browser just to answer a policy question
        return None
    pg = S["page"]
    h = pg.evaluate_handle(f"document.elementFromPoint({x}, {y})?.closest('a,button,input,select,textarea,[role],[onclick]') || document.elementFromPoint({x}, {y})")
    return pg.evaluate(_META_JS, h)


def _meta_focused():
    if S["ctx"] is None or S["page"] is None:
        return None
    pg = S["page"]
    return pg.evaluate(f"({_META_JS})(document.activeElement)")


# --------------------------------------------------------------------------- tools the AI uses

def _guard(fn):
    """Run on the browser thread and turn errors into short messages the model can act on."""
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return _run(fn, *a, **kw)
        except LookupError as e:
            return str(e)
        except Exception as e:
            msg = str(e).splitlines()[0][:300]
            if "Timeout" in type(e).__name__ or "Timeout" in msg:
                return f"That took too long ({msg}). Take a browser_snapshot to see where the page is."
            return f"Browser error: {msg}"
    return wrapper


@skill
@_guard
def browser_open(url: str, new_tab: bool = False) -> str:
    """Open a web page in Argus' real browser (JavaScript, logins you made, cookies) and return a numbered snapshot of it.
    Use this instead of fetch_url when you need to interact with a site, or when a page needs JavaScript.

    Args:
        url: public http(s) address; "https://" is added if missing
        new_tab: open it in a new tab instead of the current one
    """
    url = url.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
        url = "https://" + url
    why = blocked_reason(url)
    if why:
        return f"browser_open blocked: {why}"
    pg = _page()
    if new_tab:
        pg = S["page"] = S["ctx"].new_page()
    pg.goto(url, wait_until="domcontentloaded", timeout=30000)
    return _snapshot(pg)


@skill
@_guard
def browser_snapshot() -> str:
    """List what is on the current page now: headings and every visible link, button and field, each with a number
    to use in browser_click / browser_type / browser_select."""
    return _snapshot(_page())


@skill
@_guard
def browser_read(max_chars: int = 12000) -> str:
    """The main text of the current page as markdown (articles, results, tables), without menus and ads."""
    pg = _page()
    _settle(pg)
    html = pg.content()
    try:
        import trafilatura

        text = trafilatura.extract(html, output_format="markdown", include_links=True, include_tables=True, url=pg.url)
    except Exception:
        text = None
    text = text or pg.locator("body").inner_text(timeout=5000)
    return _clip(f"{pg.title()} ({pg.url})\n\n{text}", max_chars)


@skill
@_guard
def browser_click(ref: int) -> str:
    """Click element [ref] from the latest snapshot (a link, button, tab, checkbox...). Returns the page afterwards.

    Args:
        ref: the element's number from browser_snapshot
    """
    loc, _ = _locator(ref)
    pg = _page()
    pages_before = len(S["ctx"].pages)
    loc.scroll_into_view_if_needed(timeout=5000)
    loc.click(timeout=10000)
    _settle(pg)
    if len(S["ctx"].pages) > pages_before:  # it opened a new tab: follow it
        S["page"] = S["ctx"].pages[-1]
        _settle(S["page"])
    return _snapshot(S["page"])


@skill
@_guard
def browser_type(ref: int, text: str, submit: bool = False) -> str:
    """Type text into field [ref] (replacing what's there). Returns the page afterwards.

    Args:
        ref: the field's number from browser_snapshot
        text: what to type
        submit: press Enter afterwards (e.g. to search)
    """
    loc, meta = _locator(ref)
    if meta.get("password") or looks_like_card(text):
        return "Not typed: Argus never types passwords or card numbers."
    loc.scroll_into_view_if_needed(timeout=5000)
    try:
        loc.fill(text, timeout=8000)
    except Exception:
        loc.click(timeout=5000)
        loc.press_sequentially(text, delay=15)
    if submit:
        loc.press("Enter")
    pg = _page()
    _settle(pg)
    return _snapshot(pg)


@skill
@_guard
def browser_select(ref: int, option: str) -> str:
    """Choose an option in dropdown [ref] by its visible text. Returns the page afterwards.

    Args:
        ref: the dropdown's number from browser_snapshot
        option: the option's text, as listed in the snapshot
    """
    loc, _ = _locator(ref)
    try:
        loc.select_option(label=option, timeout=8000)
    except Exception:
        loc.select_option(value=option, timeout=8000)
    pg = _page()
    _settle(pg)
    return _snapshot(pg)


@skill
@_guard
def browser_press(key: str) -> str:
    """Press a key in the page: Enter, Escape, Tab, ArrowDown, PageDown, or a combination like Control+A.

    Args:
        key: the key name
    """
    if not re.fullmatch(r"[A-Za-z0-9+]{1,30}", key or ""):
        return "Use a key name like Enter, Escape, Tab, ArrowDown or Control+A."
    pg = _page()
    pg.keyboard.press(key)
    _settle(pg)
    return _snapshot(pg)


@skill
@_guard
def browser_scroll(direction: str = "down", ref: int = 0) -> str:
    """Scroll the page (or bring element [ref] into view) and return the snapshot.

    Args:
        direction: "down", "up", "top" or "bottom"
        ref: optional element number to scroll to instead
    """
    pg = _page()
    if ref:
        loc, _ = _locator(ref)
        loc.scroll_into_view_if_needed(timeout=5000)
    else:
        js = {"down": "scrollBy(0, innerHeight * 0.85)", "up": "scrollBy(0, -innerHeight * 0.85)", "top": "scrollTo(0, 0)",
              "bottom": "scrollTo(0, document.documentElement.scrollHeight)"}.get(direction, "scrollBy(0, innerHeight * 0.85)")
        pg.evaluate(js)
        pg.wait_for_timeout(600)
    return _snapshot(pg)


@skill
@_guard
def browser_back() -> str:
    """Go back to the previous page."""
    pg = _page()
    pg.go_back(wait_until="domcontentloaded", timeout=20000)
    return _snapshot(pg)


@skill
@_guard
def browser_wait(seconds: float = 2, text: str = "") -> str:
    """Wait for the page: a number of seconds, or until some text appears (up to 30 s). Returns the snapshot.

    Args:
        seconds: how long to wait (max 30)
        text: optional text to wait for instead
    """
    pg = _page()
    if text:
        try:
            pg.get_by_text(text, exact=False).first.wait_for(timeout=30000)
        except Exception:
            return f"{text!r} didn't appear within 30 s.\n\n" + _snapshot(pg)
    else:
        pg.wait_for_timeout(int(min(max(float(seconds), 0), 30) * 1000))
    return _snapshot(pg)


@skill
@_guard
def browser_tabs(switch_to: int = 0, close: int = 0) -> str:
    """List open tabs, switch to tab N, or close tab N.

    Args:
        switch_to: tab number to switch to (from this list), 0 to only list
        close: tab number to close, 0 for none
    """
    _page()
    tabs = [p for p in S["ctx"].pages if not p.is_closed()]
    if close and 1 <= close <= len(tabs) and len(tabs) > 1:
        tabs[close - 1].close()
        tabs = [p for p in S["ctx"].pages if not p.is_closed()]
        S["page"] = tabs[-1]
    if switch_to and 1 <= switch_to <= len(tabs):
        S["page"] = tabs[switch_to - 1]
        S["page"].bring_to_front()
        return _snapshot(S["page"])
    return "\n".join(f"{i}. {'(current) ' if p is S['page'] else ''}{p.title()[:80]} - {p.url[:120]}"
                     for i, p in enumerate(tabs, 1))


@skill
@_guard
def browser_screenshot(full_page: bool = False) -> str:
    """Take a screenshot of the current page with the element numbers drawn on it, and show it to the owner.
    Use it when the layout matters (charts, images, maps, canvas apps) or to check your work.

    Args:
        full_page: capture the whole page, not only the visible part
    """
    pg = _page()
    _snapshot(pg)
    pg.evaluate(_MARKS_ON)
    try:
        out_dir = Path(_cfg()["data_dir"]) / "images"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"browser-{datetime.now():%Y%m%d-%H%M%S-%f}.png"
        pg.screenshot(path=str(path), full_page=bool(full_page))
    finally:
        pg.evaluate(_MARKS_OFF)
    return f"Screenshot of {pg.title()[:80]} ({pg.url[:150]}).\nImage saved: {path}"


_MARKS_ON = r"""() => { for (const el of document.querySelectorAll('[data-argus-ref]')) { const r = el.getBoundingClientRect();
  if (r.width < 1 || r.bottom < 0 || r.top > innerHeight) continue; const b = document.createElement('div');
  b.className = '__argus_mark'; b.textContent = el.getAttribute('data-argus-ref');
  b.style.cssText = `position:fixed;left:${Math.max(0, r.left)}px;top:${Math.max(0, r.top - 14)}px;z-index:2147483647;` +
    'background:#7c6cff;color:#fff;font:bold 11px/14px sans-serif;padding:0 3px;border-radius:3px;pointer-events:none';
  document.documentElement.appendChild(b); } }"""
_MARKS_OFF = "() => document.querySelectorAll('.__argus_mark').forEach(e => e.remove())"


@skill
@_guard
def browser_click_xy(x: float, y: float) -> str:
    """Click at a point (CSS pixels in the 1280x860 viewport), for maps, canvases and custom widgets that have no
    numbered element. Prefer browser_click(ref) when the element is in the snapshot.

    Args:
        x: horizontal position from the left
        y: vertical position from the top
    """
    pg = _page()
    pg.mouse.click(float(x), float(y))
    _settle(pg)
    return _snapshot(pg)


@skill
@_guard
def browser_close() -> str:
    """Close Argus' browser (your sign-ins stay saved in its profile)."""
    _stop()
    return "Browser closed."


BROWSER_TOOLS = ["browser_open", "browser_snapshot", "browser_read", "browser_click", "browser_type", "browser_select",
                 "browser_press", "browser_scroll", "browser_back", "browser_wait", "browser_tabs", "browser_screenshot",
                 "browser_click_xy", "browser_close"]


# --------------------------------------------------------------------------- for you: sign in, install, status

def login(url: str = "https://accounts.google.com") -> None:
    """Open a visible browser window on Argus' own profile so you can sign in to sites yourself. Blocks until closed."""
    def show():
        _start(headless=False)
        pg = S["page"]
        why = blocked_reason(url)
        if not why:
            pg.goto(url)
        return True

    _run(show)
    print("A browser window is open. Sign in to the sites you want Argus to use, then close the window.", flush=True)
    while True:
        time.sleep(1)
        try:
            alive = _run(lambda: S["ctx"] is not None and any(not p.is_closed() for p in S["ctx"].pages))
        except Exception:
            alive = False
        if not alive:
            break
    _run(_stop)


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
    return {"installed": installed, "running": S["ctx"] is not None, "engine": S["engine"],
            "headless": S["headless"]}
