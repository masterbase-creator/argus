"""The app directory: search the official MCP Registry (registry.modelcontextprotocol.io) from Settings > Connected apps.

Each result is turned into a ready-to-fill "Add an app" form: a remote server (its https URL, plus the headers it
needs) or a local one (npx for npm packages, uvx for Python packages, docker for images), plus the keys it asks for.
Nothing is installed or connected until you press Add.

Trust: the registry checks that a publisher owns the namespace it publishes under (a domain like com.notion, or a
GitHub account). A result is marked verified ("official") when its namespace is a verified domain and the server runs
on that same domain, so that domain's owner runs it (notion.com for Notion, but also any company for its own
wrapper: the UI says to check the domain is the app's own). Everything else is a community server.
"""

from __future__ import annotations

import re
import threading
import time
from urllib.parse import urlparse

REGISTRY = "https://registry.modelcontextprotocol.io/v0/servers"
TIMEOUT = 12
CACHE_SECONDS = 600
_CACHE: dict[tuple, tuple[float, dict]] = {}
_LOCK = threading.Lock()


def _get(params: dict) -> dict:
    import httpx

    from . import __version__

    r = httpx.get(REGISTRY, params=params, timeout=TIMEOUT, headers={"User-Agent": f"argus/{__version__}"},
                  follow_redirects=True)
    r.raise_for_status()
    return r.json()


def _site(host: str) -> str:
    """The registrable part of a host, roughly: mcp.notion.com -> notion.com, api.example.co.uk -> example.co.uk."""
    parts = [p for p in (host or "").lower().split(".") if p]
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "net", "ac", "gov", "edu"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def publisher(name: str, urls: list[str]) -> dict:
    """Who publishes the server, from its registry namespace: {"by": label, "official": bool, "kind": ...}."""
    ns = (name or "").split("/", 1)[0]
    if ns.startswith("io.github."):
        return {"by": "GitHub: " + ns[len("io.github."):], "official": False, "kind": "github"}
    if ns.startswith("ai.smithery"):
        return {"by": "Smithery (hosts others' servers)", "official": False, "kind": "host"}
    domain = ".".join(reversed(ns.split(".")))
    site = _site(domain)
    official = bool(urls) and all(_site(urlparse(u).hostname or "") == site for u in urls)
    return {"by": site or ns, "official": official, "kind": "domain"}


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:30] or "app"


_PLACEHOLDER = re.compile(r"\{([^}]+)\}")


def _need_from_header(h: dict) -> list | None:
    """A header the server needs: [key, label, "header", prefix, {optional, secret}], or None if it has a fixed value."""
    value = str(h.get("value") or "")
    m = _PLACEHOLDER.search(value)
    if value and not m:
        return None
    prefix = value[:m.start()] if m else ""
    label = (h.get("description") or (m.group(1) if m else h.get("name")) or "Value").strip()
    return [h["name"], label[:120], "header", prefix,
            {"optional": not h.get("isRequired", True), "secret": h.get("isSecret", True)}]


def _need_from_env(v: dict) -> list:
    label = (v.get("description") or v["name"]).strip()
    return [v["name"], label[:120], "env", "", {"optional": not v.get("isRequired"), "secret": bool(v.get("isSecret"))}]


def _args(items: list) -> list[str]:
    out = []
    for a in items or []:
        val = a.get("value") or a.get("default")
        if a.get("type") == "named":
            if val:
                out += [a["name"], str(val)]
            elif not a.get("isRequired"):
                continue
        elif val:
            out.append(str(val))
    return out


def to_spec(server: dict) -> dict | None:
    """A registry server as {spec, need, transport}, or None when Argus can't run it (e.g. only an SSE endpoint)."""
    remotes = [r for r in server.get("remotes") or [] if r.get("type") == "streamable-http" and str(r.get("url", "")).startswith("https://")]
    if remotes:
        r = remotes[0]
        need = [n for n in (_need_from_header(h) for h in r.get("headers") or []) if n]
        if _PLACEHOLDER.search(r["url"]):
            return None  # a URL with parts to fill in: rare, and better done by pasting the config
        return {"spec": {"url": r["url"]}, "need": need, "transport": "http"}
    for p in server.get("packages") or []:
        if (p.get("transport") or {}).get("type") != "stdio":
            continue
        ident, ver, kind = p.get("identifier") or "", p.get("version") or "", p.get("registryType")
        if not ident:
            continue
        if kind == "npm":
            cmd, args = "npx", ["-y", f"{ident}@{ver}" if ver else ident]
        elif kind == "pypi":
            cmd, args = "uvx", [f"{ident}=={ver}" if ver else ident]
        elif kind == "oci":
            cmd, args = "docker", ["run", "-i", "--rm"]
            env = [e["name"] for e in p.get("environmentVariables") or []]
            for e in env:
                args += ["-e", e]
            args.append(ident if ":" in ident.split("/")[-1] or not ver else f"{ident}:{ver}")
        else:
            continue
        args += _args(p.get("packageArguments"))
        need = [_need_from_env(v) for v in p.get("environmentVariables") or [] if not v.get("value")]
        return {"spec": {"command": cmd, "args": _args(p.get("runtimeArguments")) + args if kind != "oci" else args},
                "need": need, "transport": "stdio", "runtime": cmd}
    return None


def _entry(item: dict) -> dict | None:
    s = item.get("server") or {}
    meta = (item.get("_meta") or {}).get("io.modelcontextprotocol.registry/official") or {}
    if meta.get("status") not in (None, "active"):
        return None
    how = to_spec(s)
    if not how:
        return None
    urls = [how["spec"]["url"]] if how["transport"] == "http" else []
    pub = publisher(s["name"], urls)
    title = s.get("title") or s["name"].split("/")[-1].replace("-", " ").title()
    if re.fullmatch(r"(?i)(the )?(mcp|mcp server|server|remote mcp( server)?)", title.strip()) and pub["kind"] == "domain":
        title = pub["by"].split(".")[0].capitalize()  # "Mcp" by notion.com -> "Notion"
    return {"id": s["name"], "title": title[:80], "description": (s.get("description") or "")[:300],
            "version": s.get("version") or "", "website": s.get("websiteUrl") or "",
            "repository": (s.get("repository") or {}).get("url") or "",
            "suggested_name": _slug(title), **pub, **how}


def search(q: str = "", cursor: str = "", limit: int = 30) -> dict:
    """Search the registry. Returns {"items": [...], "next": cursor or ""}. Raises ValueError when it can't be reached."""
    params = {"limit": max(1, min(int(limit or 30), 100)), "version": "latest"}
    if q.strip():
        params["search"] = q.strip()[:100]
    if cursor:
        params["cursor"] = cursor[:300]
    key = tuple(sorted(params.items()))
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        data = _get(params)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Couldn't reach the MCP Registry ({type(e).__name__}). Check your internet connection.") from None
    items = [e for e in (_entry(x) for x in data.get("servers") or []) if e]
    word = q.strip().lower()

    def rank(e):
        exact = bool(word) and (e["by"].split(".")[0] == word or e["title"].lower() == word)
        return (not (exact and e["official"]), not exact, not e["official"], e["kind"] == "host", e["transport"] != "http")

    items.sort(key=rank)  # stable: keeps the registry's order otherwise
    out = {"items": items, "next": (data.get("metadata") or {}).get("nextCursor") or ""}
    with _LOCK:
        if len(_CACHE) > 200:
            _CACHE.clear()
        _CACHE[key] = (time.time(), out)
    return out
