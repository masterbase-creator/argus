"""Connect Argus to other MCP servers, so the assistant and your teammates can use thousands of apps.

Any server that speaks the Model Context Protocol works: a local one Argus starts for you (usually `npx ...` or
`uvx ...`, the same snippet you would give Claude Desktop) or a remote one at an https URL. Each tool the server offers
becomes an Argus tool named `mcp__<server>__<tool>`.

Safety, the same as every other Argus tool:
- A tool the server marks read-only runs freely; its output is fenced as untrusted (like a web page).
- Every other tool asks you first ("ask" servers, the default). "Auto" servers run those tools without asking, except
  after untrusted content was read in the same task (possible prompt injection), when they ask again.
- "Read only" servers expose only their read-only tools.
- Tokens and keys you give a server (its environment variables and HTTP headers) are encrypted at rest, scrubbed from
  every tool output and refused in every tool argument. Servers get a minimal environment, never Argus's own.

Connections are made lazily and kept open in a background thread for a few minutes, so a teammate can call a tool many
times without restarting the server. Tool lists are cached in the encrypted store, so Argus knows every server's tools
without starting them.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import inspect
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

SERVERS_KEY = "mcp_servers"
TOOLS_KEY = "mcp_tools"
PREFIX = "mcp__"
MODES = ("ask", "auto", "read")
IDLE_SECONDS = 600
CALL_TIMEOUT = 300
CONNECT_TIMEOUT = 90
MAX_RESULT = 20000
_NAME_RE = re.compile(r"[^a-z0-9_]+")
_REGISTERED: dict[str, tuple[str, str]] = {}  # argus tool name -> (server, tool)
_SEEN: dict[str, tuple] = {}  # data dir -> (mtimes of the servers and tools files) at the last register_all


# --------------------------------------------------------------------------- configuration

def _store():
    from . import skills

    return skills.store()


def slug(name: str) -> str:
    s = _NAME_RE.sub("_", (name or "").lower()).strip("_")
    return re.sub(r"_+", "_", s)[:40] or "server"


def tool_name(server: str, tool: str) -> str:
    """OpenAI and Anthropic allow ^[a-zA-Z0-9_-]{1,64}$ for tool names."""
    raw = f"{PREFIX}{slug(server)}__{_NAME_RE.sub('_', tool.lower()).strip('_') or 'tool'}"
    if len(raw) <= 64:
        return raw
    return raw[:57] + "_" + hashlib.sha1(raw.encode()).hexdigest()[:6]


def servers() -> list[dict]:
    return list(_store().get(SERVERS_KEY, []) or [])


def get_server(name: str) -> dict | None:
    return next((s for s in servers() if s["name"] == name), None)


def _clean(spec: dict) -> dict:
    """Validate one server definition. Raises ValueError with a message for the user."""
    if not str(spec.get("name") or "").strip():
        raise ValueError("Give the server a short name, like github or notion.")
    name = slug(str(spec["name"]))
    url = str(spec.get("url") or "").strip()
    command = str(spec.get("command") or "").strip()
    if bool(url) == bool(command):
        raise ValueError("A server needs either a command (a local server) or a URL (a remote one), not both.")
    out: dict[str, Any] = {"name": name, "enabled": bool(spec.get("enabled", True)),
                           "mode": spec.get("mode") if spec.get("mode") in MODES else "ask",
                           "disabled_tools": sorted({str(t) for t in (spec.get("disabled_tools") or [])})}
    if url:
        if not re.match(r"^https?://", url):
            raise ValueError("A remote server's URL must start with https:// (or http:// on your own machine).")
        if url.startswith("http://") and not re.match(r"^http://(localhost|127\.0\.0\.1|\[::1\])(:|/|$)", url):
            raise ValueError("Use https:// for remote servers; plain http:// is only allowed on this computer.")
        headers = {str(k): str(v) for k, v in (spec.get("headers") or {}).items() if str(k).strip()}
        out.update(transport="http", url=url, headers=headers)
    else:
        args = spec.get("args") or []
        if isinstance(args, str):
            import shlex

            args = shlex.split(args)
        env = {str(k): str(v) for k, v in (spec.get("env") or {}).items() if str(k).strip()}
        if ("/" in command or "\\" in command) and not Path(command).expanduser().is_absolute():
            command = str(Path(command).absolute())  # the server runs in its own folder, so make paths absolute
        out.update(transport="stdio", command=str(Path(command).expanduser()) if command.startswith("~") else command,
                   args=[str(a) for a in args], env=env)
    return out


def save_server(spec: dict, replace: str | None = None) -> dict:
    """Add or update a server. Keeps the secrets of an existing server when the new spec leaves them blank."""
    clean = _clean(spec)
    old = get_server(replace or clean["name"])
    if old:
        for key in ("env", "headers"):
            if key in clean:  # a blank value means "keep what you had" (the UI never shows stored secrets)
                clean[key] = {k: (v if v else (old.get(key) or {}).get(k, "")) for k, v in clean[key].items()}

    def upd(lst):
        lst[:] = [s for s in lst if s["name"] not in (clean["name"], replace)] + [clean]

    _store().update(SERVERS_KEY, upd, [])
    if replace and replace != clean["name"]:
        _drop_tools(replace)
    _register_secrets()
    close(clean["name"])
    return clean


def _drop_tools(name: str) -> None:
    _store().update(TOOLS_KEY, lambda d: d.pop(name, None), {})
    register_all()


def remove_server(name: str) -> bool:
    found = []

    def upd(lst):
        found.extend(s for s in lst if s["name"] == name)
        lst[:] = [s for s in lst if s["name"] != name]

    _store().update(SERVERS_KEY, upd, [])
    _drop_tools(name)
    close(name)
    return bool(found)


def update_server(name: str, **changes) -> dict:
    s = get_server(name)
    if not s:
        raise ValueError(f"No MCP server called {name}.")
    s = {**s, **{k: v for k, v in changes.items() if k in ("enabled", "mode", "disabled_tools")}}
    out = save_server(s)
    register_all()
    return out


def parse_config(text: str) -> list[dict]:
    """Read the JSON snippet a server's docs give you. Accepts Claude Desktop / Cursor ({"mcpServers": {...}}),
    VS Code ({"servers": {...}}), a bare {"name": {...}} map, or a single server object with a "name"."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"That isn't valid JSON ({e.msg}, line {e.lineno}).") from None
    if not isinstance(data, dict):
        raise ValueError("Paste a JSON object, like the mcpServers snippet from the server's instructions.")
    block = data.get("mcpServers") or data.get("servers")
    if block is None and isinstance(data.get("mcp"), dict):  # VS Code settings.json
        block = data["mcp"].get("servers")
    if block is None:
        if "command" in data or "url" in data:
            block = {data.get("name") or "server": data}
        elif all(isinstance(v, dict) for v in data.values()) and data:
            block = data
        else:
            raise ValueError("Couldn't find any servers in that JSON.")
    out = []
    for name, spec in block.items():
        if not isinstance(spec, dict):
            continue
        url = spec.get("url") or spec.get("serverUrl") or spec.get("httpUrl")
        out.append({"name": name, "command": spec.get("command"), "args": spec.get("args") or [],
                    "env": spec.get("env") or {}, "url": url, "headers": spec.get("headers") or {}})
    if not out:
        raise ValueError("Couldn't find any servers in that JSON.")
    return out


def public(spec: dict) -> dict:
    """A server as the UI may see it: secrets replaced by a mark that they're set."""
    out = {k: v for k, v in spec.items() if k not in ("env", "headers")}
    for key in ("env", "headers"):
        if key in spec:
            out[key] = {k: ("•••" if v else "") for k, v in (spec.get(key) or {}).items()}
    tools = (_store().get(TOOLS_KEY, {}) or {}).get(spec["name"]) or {}
    out["tools"] = [{"name": t["name"], "title": t.get("title") or "", "description": (t.get("description") or "")[:300],
                     "read_only": bool(t.get("read_only")), "argus_name": tool_name(spec["name"], t["name"]),
                     "on": t["name"] not in (spec.get("disabled_tools") or [])} for t in tools.get("tools", [])]
    out["checked"] = tools.get("at")
    out["error"] = tools.get("error")
    out["server_info"] = tools.get("server_info")
    return out


def _register_secrets() -> None:
    from . import security

    for s in servers():
        for v in list((s.get("env") or {}).values()) + list((s.get("headers") or {}).values()):
            security.register_secret(v)
            m = re.match(r"(?i)^(bearer|token|basic)\s+(.+)$", v or "")
            if m:
                security.register_secret(m.group(2))


# --------------------------------------------------------------------------- the background connections

class _Conn:
    """One open connection, owned by a task on the background loop. Requests arrive on a queue."""

    def __init__(self, spec: dict):
        self.spec = spec
        self.queue: asyncio.Queue = asyncio.Queue()
        self.task: asyncio.Task | None = None
        self.ready: asyncio.Future = asyncio.get_running_loop().create_future()

    async def run(self) -> None:
        from mcp import Client
        from mcp_types import Implementation

        from . import __version__

        async with contextlib.AsyncExitStack() as stack:
            try:
                transport = await _transport(self.spec, stack)
                client = await stack.enter_async_context(Client(
                    transport, read_timeout_seconds=CALL_TIMEOUT,
                    client_info=Implementation(name="argus", version=__version__)))
                if not self.ready.done():
                    self.ready.set_result(client)
            except BaseException as e:  # noqa: BLE001 - report any start-up failure to the caller
                if not self.ready.done():
                    self.ready.set_exception(e if isinstance(e, Exception) else RuntimeError(str(e)))
                return
            while True:
                try:
                    fn, fut = await asyncio.wait_for(self.queue.get(), IDLE_SECONDS)
                except asyncio.TimeoutError:
                    return
                if fn is None:
                    return
                try:
                    res = await fn(client)
                    if not fut.done():
                        fut.set_result(res)
                except BaseException as e:  # noqa: BLE001
                    if not fut.done():
                        fut.set_exception(e if isinstance(e, Exception) else RuntimeError(str(e)))
                    if not isinstance(e, Exception):
                        raise


async def _transport(spec: dict, stack: contextlib.AsyncExitStack):
    if spec["transport"] == "http":
        from mcp.client.streamable_http import streamable_http_client
        from mcp.shared._httpx_utils import create_mcp_http_client

        http = await stack.enter_async_context(create_mcp_http_client(headers=spec.get("headers") or None))
        return streamable_http_client(spec["url"], http_client=http)
    from mcp.client.stdio import StdioServerParameters, stdio_client

    log = _log_path(spec["name"])
    errlog = stack.enter_context(open(log, "a", encoding="utf-8", errors="replace"))
    errlog.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} starting {spec['command']}\n")
    errlog.flush()
    params = StdioServerParameters(command=spec["command"], args=spec.get("args") or [], env=spec.get("env") or None,
                                   cwd=str(_workdir(spec["name"])))
    return stdio_client(params, errlog=errlog)


def _log_path(name: str) -> Path:
    d = Path(_store().data_dir) / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"mcp-{slug(name)}.log"


def _workdir(name: str) -> Path:
    d = Path(_store().data_dir) / "mcp" / slug(name)
    d.mkdir(parents=True, exist_ok=True)
    return d


class _Runtime:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.conns: dict[str, _Conn] = {}
        self.lock = threading.Lock()
        threading.Thread(target=self.loop.run_forever, name="argus-mcp", daemon=True).start()

    def submit(self, coro, timeout: float):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    async def _conn(self, spec: dict) -> Any:
        c = self.conns.get(spec["name"])
        if c and c.spec == spec and c.task and not c.task.done():
            return c, await c.ready
        if c:
            await self._close(spec["name"])
        c = _Conn(spec)
        c.task = asyncio.create_task(c.run())
        self.conns[spec["name"]] = c
        try:
            client = await asyncio.wait_for(asyncio.shield(c.ready), CONNECT_TIMEOUT)
        except BaseException:
            await self._close(spec["name"])
            raise
        return c, client

    async def run(self, spec: dict, fn):
        c, _ = await self._conn(spec)
        fut = asyncio.get_running_loop().create_future()
        await c.queue.put((fn, fut))
        done, _ = await asyncio.wait({fut, c.task}, timeout=CALL_TIMEOUT + 10, return_when=asyncio.FIRST_COMPLETED)
        if fut in done:
            return fut.result()
        if c.task in done:
            self.conns.pop(spec["name"], None)
            raise RuntimeError("the server stopped (see its log in Settings > Connected apps)")
        raise TimeoutError(f"no answer after {CALL_TIMEOUT} s")

    async def _close(self, name: str) -> None:
        c = self.conns.pop(name, None)
        if not c or not c.task:
            return
        if not c.task.done():
            await c.queue.put((None, None))
            try:
                await asyncio.wait_for(c.task, 10)
            except BaseException:  # noqa: BLE001
                c.task.cancel()


_RT: _Runtime | None = None
_RT_LOCK = threading.Lock()


def _rt() -> _Runtime:
    global _RT
    with _RT_LOCK:
        if _RT is None:
            import atexit

            _RT = _Runtime()
            atexit.register(close)  # stop the servers Argus started when Argus quits
        return _RT


def close(name: str | None = None) -> None:
    if _RT is None:
        return
    names = [name] if name else list(_RT.conns)
    for n in names:
        try:
            _RT.submit(_RT._close(n), 15)
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- tools

def refresh(name: str) -> dict:
    """Connect, read the server's tools and cache them. Returns the public view, with "error" set on failure."""
    spec = get_server(name)
    if not spec:
        raise ValueError(f"No MCP server called {name}.")

    async def list_all(client):
        tools, cursor = [], None
        for _ in range(50):
            res = await client.list_tools(cursor=cursor)
            tools += res.tools
            cursor = getattr(res, "next_cursor", None)
            if not cursor:
                break
        info = getattr(getattr(client, "session", None), "server_info", None) or getattr(client, "server_info", None)
        return tools, info

    entry: dict[str, Any] = {"at": int(time.time())}
    try:
        tools, info = _rt().submit(_rt().run(spec, list_all), CONNECT_TIMEOUT + 60)
        entry["tools"] = [_tool_entry(t) for t in tools]
        if info is not None:
            entry["server_info"] = {"name": getattr(info, "name", ""), "version": getattr(info, "version", "")}
    except Exception as e:  # noqa: BLE001
        from . import security

        old = (_store().get(TOOLS_KEY, {}) or {}).get(name) or {}
        entry["tools"] = old.get("tools", [])  # keep the last good list
        entry["error"] = security.redact(_explain(e, name))[:600]
    _store().update(TOOLS_KEY, lambda d: d.__setitem__(name, entry), {})
    register_all()
    return public(get_server(name))


def _tool_entry(t) -> dict:
    ann = getattr(t, "annotations", None)
    schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {}
    if hasattr(schema, "model_dump"):
        schema = schema.model_dump(exclude_none=True)
    return {"name": t.name, "title": getattr(t, "title", None) or (getattr(ann, "title", None) if ann else None) or "",
            "description": (t.description or "")[:2000], "input_schema": schema or {"type": "object", "properties": {}},
            "read_only": bool(ann and getattr(ann, "read_only_hint", False)),
            "destructive": bool(ann and getattr(ann, "destructive_hint", False))}


def _explain(e: BaseException, name: str | None = None) -> str:
    if isinstance(e, BaseExceptionGroup):  # anyio task groups wrap the real error
        inner = [x for x in e.exceptions]
        if inner:
            return _explain(inner[0], name)
    msg = str(e) or type(e).__name__
    if "Connection closed" in msg and name:
        tail = ""
        try:
            lines = [x for x in _log_path(name).read_text(errors="replace").splitlines() if x.strip()]
            tail = " Last lines of its log: " + " | ".join(lines[-3:])[-400:]
        except OSError:
            pass
        return "The server stopped right after starting." + tail
    if isinstance(e, FileNotFoundError):
        return f"Couldn't start the command ({msg}). Is it installed? Local servers usually need Node.js (npx) or uv (uvx)."
    if isinstance(e, (TimeoutError, asyncio.TimeoutError)):
        return "The server didn't answer in time. Check the command or URL, and the server's log."
    if "401" in msg or "403" in msg:
        return f"The server refused the connection ({msg}). Check the token or header it needs."
    return f"{type(e).__name__}: {msg}"


def call(server: str, tool: str, args: dict) -> str:
    spec = get_server(server)
    if not spec or not spec.get("enabled", True):
        return f"The MCP server {server!r} is turned off or was removed."

    async def go(client):
        return await client.call_tool(tool, args or {})

    try:
        res = _rt().submit(_rt().run(spec, go), CALL_TIMEOUT + 60)
    except Exception as e:  # noqa: BLE001
        return f"{server} could not run {tool}: {_explain(e, server)}"
    return _render(res)


def _render(res) -> str:
    parts = []
    for c in getattr(res, "content", None) or []:
        kind = getattr(c, "type", "")
        if kind == "text":
            parts.append(c.text)
        elif kind == "image":
            parts.append(f"[image: {getattr(c, 'mime_type', '') or getattr(c, 'mimeType', '')}]")
        elif kind == "audio":
            parts.append("[audio]")
        elif kind == "resource":
            r = getattr(c, "resource", None)
            parts.append(getattr(r, "text", None) or f"[file: {getattr(r, 'uri', '')}]")
        elif kind == "resource_link":
            parts.append(f"[link: {getattr(c, 'name', '')} {getattr(c, 'uri', '')}]")
    sc = getattr(res, "structured_content", None)
    if sc and not parts:
        parts.append(json.dumps(sc, ensure_ascii=False, default=str, indent=1))
    text = "\n".join(p for p in parts if p) or "(no output)"
    if getattr(res, "is_error", False):
        text = "The tool reported an error: " + text
    return text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + f"\n\n[...truncated {len(text) - MAX_RESULT} chars]"


_PY = {"string": str, "integer": int, "number": float, "boolean": bool, "array": list, "object": dict}


def _proxy(server: str, t: dict):
    """A function the rest of Argus treats like any skill: its JSON schema is the server's own."""
    name = tool_name(server, t["name"])
    schema = dict(t.get("input_schema") or {})
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    if schema.get("type") != "object":
        schema = {"type": "object", "properties": {}}

    def proxy(**kwargs):
        return call(server, t["name"], kwargs)

    params = []
    required = set(schema.get("required") or [])
    for p, ps in (schema.get("properties") or {}).items():
        if not p.isidentifier() or p in ("self",):
            continue
        typ = _PY.get(ps.get("type") if isinstance(ps, dict) and isinstance(ps.get("type"), str) else "", str)
        params.append(inspect.Parameter(p, inspect.Parameter.KEYWORD_ONLY, annotation=typ,
                                        default=inspect.Parameter.empty if p in required else None))
    proxy.__signature__ = inspect.Signature(params)
    proxy.__annotations__ = {p.name: p.annotation for p in params}
    proxy.__name__ = proxy.__qualname__ = name
    label = t.get("title") or t["name"]
    desc = (t.get("description") or label).strip()
    proxy.__doc__ = f"[{server} app] {desc}"[:1500]
    proxy.__argus_schema__ = {"type": "function", "function": {"name": name, "description": proxy.__doc__, "parameters": schema}}
    proxy.__argus_mcp__ = (server, t["name"])
    return proxy


def _stamp() -> tuple:
    d = Path(_store().data_dir)
    out = []
    for key in (SERVERS_KEY, TOOLS_KEY):
        try:
            out.append((d / f"{key}.enc").stat().st_mtime_ns)
        except OSError:
            out.append(0)
    return tuple(out)


def sync() -> None:
    """Pick up servers added or changed by another Argus process (the web app vs. the team runner). One stat call."""
    try:
        d = str(_store().data_dir)
        if _SEEN.get(d) != _stamp():
            register_all()
    except Exception:  # noqa: BLE001
        pass


def register_all() -> list[str]:
    """(Re)register every enabled server's cached tools as Argus skills. No server is started."""
    from . import security, skills

    try:
        _SEEN[str(_store().data_dir)] = _stamp()
    except Exception:  # noqa: BLE001
        pass
    for name in list(_REGISTERED):
        skills.SKILLS.pop(name, None)
        security.TOOL_RISK.pop(name, None)
    _REGISTERED.clear()
    try:
        cache = _store().get(TOOLS_KEY, {}) or {}
        specs = servers()
    except Exception:  # noqa: BLE001 - no store yet
        return []
    _register_secrets()
    for spec in specs:
        if not spec.get("enabled", True):
            continue
        off = set(spec.get("disabled_tools") or [])
        for t in (cache.get(spec["name"]) or {}).get("tools", []):
            if t["name"] in off or (spec.get("mode") == "read" and not t.get("read_only")):
                continue
            fn = _proxy(spec["name"], t)
            if fn.__name__ in skills.SKILLS and fn.__name__ not in _REGISTERED:
                continue  # never shadow a built-in tool
            skills.SKILLS[fn.__name__] = fn
            security.TOOL_RISK[fn.__name__] = "net" if t.get("read_only") else ("mcp_auto" if spec.get("mode") == "auto" else "mcp")
            _REGISTERED[fn.__name__] = (spec["name"], t["name"])
    return list(_REGISTERED)


def registered() -> dict[str, tuple[str, str]]:
    return dict(_REGISTERED)


def describe(name: str) -> tuple[str, str] | None:
    """(server, tool) for an Argus tool name made from an MCP server, else None."""
    return _REGISTERED.get(name)
