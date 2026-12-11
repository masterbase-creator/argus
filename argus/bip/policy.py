"""BIP policy engine: which addresses a browser may reach, what it may download, and which actions need your OK.

Configured in `browser:` in config.yaml (all optional):

    browser:
      allowed_domains: []        # if set, ONLY these sites (and their subdomains)
      blocked_domains: []        # never these
      ask_domains: []            # every click or typing on these sites asks you first (your bank, your CMS...)
      ask_words: []              # extra button words that ask first, e.g. ["Proceed", "Freigeben"]
      downloads: allow           # or "block"
      download_types: []         # if set, only these extensions, e.g. [".pdf", ".csv"]
      max_download_mb: 50

Always, whatever the config says: no private, loopback, link-local or metadata addresses, no file:// or chrome://,
no typing passwords or card numbers.
"""
from __future__ import annotations

import fnmatch
import json
import re
import time
import urllib.parse

from .. import security

CONSEQUENTIAL = re.compile(
    r"\b(buy|purchase|pay|order|checkout|check out|place order|subscribe|donate|transfer|send|submit|post|publish|"
    r"tweet|reply|comment|delete|remove|erase|confirm|sign ?up|register|create account|book|reserve|apply|upload|"
    r"share|invite|accept|agree|unsubscribe|cancel|withdraw|deposit|sell|bid|add to cart|add to bag|save changes|"
    r"update|follow|like|vote|install|authorize|allow|grant)\b", re.I)
SEARCHY = re.compile(r"\b(search|find|look ?up|go|filter|query|zoek|suche|buscar|rechercher)\b", re.I)

_HOSTS: dict[str, tuple[float, str]] = {}  # host -> (checked_at, "" or why it's blocked): DNS answers, 5 min


def cfg_of(cfg: dict) -> dict:
    """The `browser:` section, with the 0.3.0 top-level keys still honoured."""
    b = dict(cfg.get("browser") or {})
    if "browser_channel" in cfg:
        b.setdefault("engine", cfg["browser_channel"])
    if "browser_headless" in cfg:
        b.setdefault("headless", cfg["browser_headless"])
    return b


def _domain_match(host: str, patterns: list[str]) -> bool:
    host = host.lower().rstrip(".")
    for p in patterns or []:
        p = str(p).lower().strip().lstrip(".")
        if not p:
            continue
        if host == p or host.endswith("." + p) or ("*" in p and fnmatch.fnmatch(host, p)):
            return True
    return False


def blocked_reason(url: str, bcfg: dict | None = None) -> str:
    """"" if a browser may load url, else why not."""
    p = urllib.parse.urlsplit(url)
    scheme = p.scheme.lower()
    if scheme in ("data", "blob", "about"):
        return ""
    if scheme not in ("http", "https", "ws", "wss"):
        return f"scheme {scheme!r} is not allowed"
    host = (p.hostname or "").lower()
    bcfg = bcfg or {}
    if _domain_match(host, bcfg.get("blocked_domains")):
        return f"{host} is on your blocked list"
    if bcfg.get("allowed_domains") and not _domain_match(host, bcfg["allowed_domains"]):
        return f"{host} isn't on your allowed list (browser.allowed_domains)"
    hit = _HOSTS.get(host)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    try:
        web = "https" if scheme in ("https", "wss") else "http"
        security.check_url(urllib.parse.urlunsplit((web,) + tuple(p)[1:]))
        why = ""
    except security.SecurityError as e:
        why = str(e)
    _HOSTS[host] = (time.time(), why)
    return why


def download_reason(filename: str, size: int | None, bcfg: dict) -> str:
    """"" if this download may be kept, else why not."""
    if str(bcfg.get("downloads", "allow")).lower() == "block":
        return "downloads are turned off (browser.downloads: block)"
    types = [t.lower() if t.startswith(".") else "." + t.lower() for t in bcfg.get("download_types") or []]
    if types and not any(filename.lower().endswith(t) for t in types):
        return f"{filename} isn't an allowed download type ({', '.join(types)})"
    limit = float(bcfg.get("max_download_mb", 50)) * 1024 * 1024
    if size is not None and size > limit:
        return f"{filename} is larger than {bcfg.get('max_download_mb', 50)} MB"
    return ""


# --------------------------------------------------------------------------- cards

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


# --------------------------------------------------------------------------- approvals

def review(tool: str, args: dict, meta: dict | None, host: str, tainted: bool, bcfg: dict) -> tuple[str, str] | None:
    """Extra rules for one browser action: ("deny"|"ask", why), or None when the normal policy applies.

    meta describes the element the action targets (role, name, type, search, inForm, formSearch, password), as the
    page snapshot reported it; None when unknown."""
    if tool == "browser_type":
        text = str(args.get("text", ""))
        if looks_like_card(text):
            return "deny", "Argus never types card numbers into websites. Enter payment details yourself."
        if meta and meta.get("password"):
            return "deny", "Argus never types passwords. Sign in yourself: `argus browser login` opens a window for you."
    if tool in ("browser_click", "browser_click_xy", "browser_type", "browser_select", "browser_press") \
            and _domain_match(host, bcfg.get("ask_domains")):
        return "ask", f"act on {host} (on your browser.ask_domains list): {_describe(meta) if meta else tool}"
    if tool == "browser_type":
        search = bool(meta and (meta.get("search") or meta.get("formSearch")))
        if args.get("submit") and not search:
            return "ask", f"submit a form on {host} by pressing Enter after typing"
        if tainted and not search:
            return "ask", f"type {str(args.get('text', ''))[:60]!r} into {_describe(meta)} on {host} after reading untrusted content"
        return None
    if tool == "browser_click":
        return _consequential(meta, host, bcfg)
    if tool == "browser_click_xy":
        return _consequential(meta, host, bcfg) if meta else ("ask", f"click at ({args.get('x')}, {args.get('y')}) on {host}")
    if tool == "browser_press" and str(args.get("key", "")).lower() in ("enter", "return", "numpadenter"):
        if meta and (meta.get("search") or meta.get("formSearch") or not meta.get("inForm")):
            return None
        return "ask", f"press Enter in {_describe(meta)} on {host} (may submit a form)"
    return None


def _consequential(meta: dict | None, host: str, bcfg: dict) -> tuple[str, str] | None:
    if not meta:
        return None
    name = str(meta.get("name", ""))
    extra = [w for w in bcfg.get("ask_words") or [] if w]
    hit = CONSEQUENTIAL.search(name) or any(re.search(r"\b" + re.escape(w) + r"\b", name, re.I) for w in extra)
    if meta.get("role") in ("button", "clickable", "menuitem", "link", "option") and hit and not SEARCHY.fullmatch(name.strip()):
        return "ask", f"click {_describe(meta)} on {host}"
    if meta.get("type") == "submit" and meta.get("inForm") and not (meta.get("formSearch") or SEARCHY.search(name)):
        return "ask", f"submit a form on {host} with {_describe(meta)}"
    return None


def _describe(meta: dict | None) -> str:
    return f'{meta.get("role", "element")} "{str(meta.get("name", ""))[:60]}"' if meta else "a field"


def redact_args(tool: str, args: dict) -> dict:
    """What a recording may keep of an action's arguments: no secrets, and typed text only in search boxes."""
    out = json.loads(security.redact(json.dumps(args)))
    return out
