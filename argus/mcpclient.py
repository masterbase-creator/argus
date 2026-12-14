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
OAUTH_KEY = "mcp_oauth"  # server -> {tokens, expires_at, client, redirect_uri}: the sign-ins (encrypted like everything)
CALLBACK_PATH = "/api/oauth/mcp/callback"
REDIRECT_BASE = "http://127.0.0.1:7860"  # the web app sets this to the address it serves on
SIGNIN_TIMEOUT = 600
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
        if spec.get("auth") == "oauth":
            out["auth"] = "oauth"
        client = spec.get("oauth_client") or {}
        if str(client.get("client_id") or "").strip():  # an OAuth app you registered yourself (servers without
            out["oauth_client"] = {"client_id": str(client["client_id"]).strip(),  # self-registration need one)
                                   "client_secret": str(client.get("client_secret") or "")}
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
        oc, was = clean.get("oauth_client"), old.get("oauth_client") or {}
        if oc and not oc["client_secret"] and oc["client_id"] == was.get("client_id"):
            oc["client_secret"] = was.get("client_secret", "")
        if old.get("auth") == "oauth" and clean.get("transport") == "http" and clean.get("url") == old.get("url"):
            clean["auth"] = "oauth"  # editing a signed-in server keeps its sign-in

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
    _store().update(OAUTH_KEY, lambda d: d.pop(name, None), {})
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
    out = {k: v for k, v in spec.items() if k not in ("env", "headers", "oauth_client")}
    for key in ("env", "headers"):
        if key in spec:
            out[key] = {k: ("•••" if v else "") for k, v in (spec.get(key) or {}).items()}
    if spec.get("oauth_client"):
        out["oauth_client"] = {"client_id": spec["oauth_client"]["client_id"],
                               "client_secret": "•••" if spec["oauth_client"].get("client_secret") else ""}
    rec = _oauth_rec(spec["name"])
    out["signed_in"] = bool(rec.get("tokens"))
    flow = _FLOWS.get(spec["name"])
    out["signin_pending"] = bool(flow and not flow.done.is_set())
    tools = (_store().get(TOOLS_KEY, {}) or {}).get(spec["name"]) or {}
    out["tools"] = [{"name": t["name"], "title": t.get("title") or "", "description": (t.get("description") or "")[:300],
                     "read_only": bool(t.get("read_only")), "argus_name": tool_name(spec["name"], t["name"]),
                     "on": t["name"] not in (spec.get("disabled_tools") or [])} for t in tools.get("tools", [])]
    out["checked"] = tools.get("at")
    out["error"] = tools.get("error")
    out["server_info"] = tools.get("server_info")
    out["needs_signin"] = bool(tools.get("needs_signin")) and not out["signin_pending"]
    return out


def _register_secrets() -> None:
    from . import security

    for s in servers():
        for v in list((s.get("env") or {}).values()) + list((s.get("headers") or {}).values()):
            security.register_secret(v)
            m = re.match(r"(?i)^(bearer|token|basic)\s+(.+)$", v or "")
            if m:
                security.register_secret(m.group(2))
        security.register_secret((s.get("oauth_client") or {}).get("client_secret"))
    try:
        signins = _store().get(OAUTH_KEY, {}) or {}
    except Exception:  # noqa: BLE001
        signins = {}
    for rec in signins.values():
        for k in ("access_token", "refresh_token"):
            security.register_secret((rec.get("tokens") or {}).get(k))
        security.register_secret((rec.get("client") or {}).get("client_secret"))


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

        headers = spec.get("headers") or {}
        auth = None
        if spec.get("auth") == "oauth" or not any(k.lower() == "authorization" for k in headers):
            auth = _oauth_provider(spec)  # inert unless the server answers 401 and asks for a sign-in
        http = await stack.enter_async_context(create_mcp_http_client(headers=headers or None, auth=auth))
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
            client = await asyncio.wait_for(asyncio.shield(c.ready), _connect_timeout(spec["name"]))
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


def _connect_timeout(name: str) -> float:
    return SIGNIN_TIMEOUT + 30 if name in _FLOWS else CONNECT_TIMEOUT


# --------------------------------------------------------------------------- signing in (OAuth)
#
# Remote servers such as Linear, Notion, Atlassian or Asana ask you to sign in in the browser instead of pasting a token.
# Argus does what Claude Desktop does: it registers itself with the server's sign-in service (or uses an OAuth app you
# give it), opens the server's sign-in page with PKCE, and receives the code at its own callback address. Tokens are
# kept in the encrypted store, refreshed automatically, scrubbed from tool output and refused in tool arguments.
#
# A sign-in only starts when you ask for one (the Sign in button or `argus mcp login`). In the background, when a
# server says the sign-in has expired and can't be refreshed, the call fails with "sign in again" instead of waiting.

class NeedsSignIn(Exception):
    pass


def _quiet_sign_in_logs() -> None:
    """The SDK logs a traceback for every interrupted sign-in; "you need to sign in" is not a crash."""
    import logging

    class _Drop(logging.Filter):
        def filter(self, record):
            exc = record.exc_info[1] if record.exc_info else None
            return not (isinstance(exc, NeedsSignIn) or (isinstance(exc, BaseExceptionGroup) and _is_signin_error(exc)))

    logging.getLogger("mcp.client.auth.oauth2").addFilter(_Drop())


_quiet_sign_in_logs()


class _Flow:
    """One sign-in in progress: the page to open, then the code the callback brings back."""

    def __init__(self, name: str, redirect_uri: str):
        self.name, self.redirect_uri = name, redirect_uri
        self.url = ""
        self.state = ""
        self.error = ""
        self.ready = threading.Event()  # the sign-in page is known, or the attempt finished
        self.done = threading.Event()
        self.code: asyncio.Future | None = None
        self.started = time.time()


_FLOWS: dict[str, _Flow] = {}


def _oauth_rec(name: str) -> dict:
    try:
        return dict((_store().get(OAUTH_KEY, {}) or {}).get(name) or {})
    except Exception:  # noqa: BLE001
        return {}


def _oauth_put(name: str, **changes) -> None:
    def upd(d):
        rec = dict(d.get(name) or {})
        rec.update(changes)
        d[name] = {k: v for k, v in rec.items() if v is not None}

    _store().update(OAUTH_KEY, upd, {})


def _redirect_uri(name: str) -> str:
    flow = _FLOWS.get(name)
    if flow:
        return flow.redirect_uri
    return _oauth_rec(name).get("redirect_uri") or (REDIRECT_BASE.rstrip("/") + CALLBACK_PATH)


class _TokenStore:
    """The SDK's TokenStorage, backed by Argus's encrypted store."""

    def __init__(self, spec: dict, redirect_uri: str):
        self.spec, self.name, self.redirect_uri = spec, spec["name"], redirect_uri

    async def get_tokens(self):
        from mcp.shared.auth import OAuthToken

        rec = _oauth_rec(self.name)
        t = rec.get("tokens")
        if not t:
            return None
        exp = rec.get("expires_at")
        return OAuthToken(**{**t, "expires_in": max(0, int(exp - time.time())) if exp else None})

    async def set_tokens(self, tokens) -> None:
        from . import security

        data = tokens.model_dump(mode="json", exclude_none=True)
        data.pop("expires_in", None)
        _oauth_put(self.name, tokens=data, redirect_uri=self.redirect_uri,
                   expires_at=(time.time() + tokens.expires_in) if tokens.expires_in else None)
        security.register_secret(tokens.access_token)
        security.register_secret(tokens.refresh_token)

    async def get_client_info(self):
        from mcp.shared.auth import OAuthClientInformationFull

        own = self.spec.get("oauth_client")
        if own:
            return OAuthClientInformationFull(
                client_id=own["client_id"], client_secret=own.get("client_secret") or None,
                redirect_uris=[self.redirect_uri],
                token_endpoint_auth_method="client_secret_post" if own.get("client_secret") else "none")
        c = _oauth_rec(self.name).get("client")
        if not c:
            return None
        info = OAuthClientInformationFull.model_validate(c)
        if info.redirect_uris and self.redirect_uri not in [str(u) for u in info.redirect_uris]:
            return None  # registered for another callback address: register again
        return info

    async def set_client_info(self, info) -> None:
        if not self.spec.get("oauth_client"):
            _oauth_put(self.name, client=info.model_dump(mode="json", exclude_none=True))


def _oauth_provider(spec: dict):
    from mcp.client.auth import OAuthClientProvider
    from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata

    from . import __version__

    name = spec["name"]
    redirect_uri = _redirect_uri(name)

    async def redirect_handler(url: str) -> None:
        flow = _FLOWS.get(name)
        if not flow:
            raise NeedsSignIn(f"{name} needs you to sign in (Settings > Connected apps > Sign in, "
                              f"or `argus mcp login {name}`).")
        from urllib.parse import parse_qs, urlparse

        flow.state = (parse_qs(urlparse(url).query).get("state") or [""])[0]
        flow.code = asyncio.get_running_loop().create_future()
        flow.url = url
        flow.ready.set()

    async def callback_handler():
        flow = _FLOWS.get(name)
        if not flow or not flow.code:
            raise NeedsSignIn(f"{name} needs you to sign in.")
        try:
            code, state, iss = await asyncio.wait_for(flow.code, SIGNIN_TIMEOUT)
        except asyncio.TimeoutError:
            raise NeedsSignIn("The sign-in wasn't finished in time. Try again.") from None
        return AuthorizationCodeResult(code=code, state=state, iss=iss or None)

    class Provider(OAuthClientProvider):
        async def _initialize(self) -> None:
            await super()._initialize()
            exp = _oauth_rec(name).get("expires_at")
            if exp:
                self.context.token_expiry_time = float(exp) - 30  # refresh a little early

    meta = OAuthClientMetadata(redirect_uris=[redirect_uri], client_name="Argus", software_id="argus",
                               software_version=__version__, grant_types=["authorization_code", "refresh_token"],
                               response_types=["code"], token_endpoint_auth_method="none")
    if (spec.get("oauth_client") or {}).get("client_secret"):
        meta.token_endpoint_auth_method = "client_secret_post"
    return Provider(server_url=spec["url"], client_metadata=meta, storage=_TokenStore(spec, redirect_uri),
                    redirect_handler=redirect_handler, callback_handler=callback_handler)


def _is_signin_error(e: BaseException) -> bool:
    if isinstance(e, BaseExceptionGroup):
        return any(_is_signin_error(x) for x in e.exceptions)
    return isinstance(e, NeedsSignIn)


def start_sign_in(name: str, redirect_uri: str | None = None, wait: float = 25.0) -> dict:
    """Begin signing in to a remote server. Returns {"url": page to open} or, when no sign-in page was needed
    (still signed in), {"done": True}. Finish with finish_sign_in() when the callback arrives."""
    spec = get_server(name)
    if not spec:
        raise ValueError(f"No MCP server called {name}.")
    if spec.get("transport") != "http":
        raise ValueError("Only remote servers (a URL) have a sign-in; local servers take keys in their settings.")
    if spec.get("auth") != "oauth":
        spec = save_server({**spec, "auth": "oauth"})
    old = _FLOWS.pop(name, None)
    if old and old.code and not old.code.done():
        _rt().loop.call_soon_threadsafe(old.code.cancel)
    close(name)
    _oauth_put(name, tokens=None, expires_at=None)  # a fresh sign-in (you may be switching accounts)
    flow = _Flow(name, redirect_uri or (REDIRECT_BASE.rstrip("/") + CALLBACK_PATH))
    _FLOWS[name] = flow

    def run():
        try:
            out = refresh(name)
            flow.error = "" if out.get("tools") is not None and not out.get("error") else (out.get("error") or "")
        except Exception as e:  # noqa: BLE001
            flow.error = _explain(e, name)
        finally:
            if _FLOWS.get(name) is flow:
                _FLOWS.pop(name, None)
            flow.done.set()
            flow.ready.set()

    threading.Thread(target=run, name=f"argus-mcp-signin-{name}", daemon=True).start()
    flow.ready.wait(wait)
    if flow.url and not flow.done.is_set():
        return {"url": flow.url}
    if flow.done.is_set():
        if flow.error:
            raise ValueError(flow.error)
        return {"done": True}
    raise ValueError("The server didn't offer a sign-in page in time. Check its URL, then try again.")


def finish_sign_in(state: str, code: str = "", iss: str = "", error: str = "") -> str:
    """The sign-in page sent the browser back. Returns the server's name; raises ValueError if the sign-in is unknown,
    expired or was refused."""
    import secrets as _secrets

    flow = next((f for f in _FLOWS.values() if f.state and state and _secrets.compare_digest(f.state, state)), None)
    if not flow or not flow.code or flow.code.done():
        raise ValueError("This sign-in has expired or was already used. Start it again from Connected apps.")
    loop = _rt().loop
    if error:
        loop.call_soon_threadsafe(flow.code.set_exception, NeedsSignIn(f"The sign-in was refused ({error})."))
        raise ValueError(f"The sign-in was refused ({error}).")
    loop.call_soon_threadsafe(flow.code.set_result, (code, state, iss))
    return flow.name


def wait_sign_in(name: str, timeout: float = 120.0) -> dict:
    """Wait for a sign-in to finish connecting (after finish_sign_in). Returns the public view."""
    flow = _FLOWS.get(name)
    if flow:
        flow.done.wait(timeout)
    return public(get_server(name))


def sign_out(name: str) -> dict:
    spec = get_server(name)
    if not spec:
        raise ValueError(f"No MCP server called {name}.")
    close(name)
    _store().update(OAUTH_KEY, lambda d: d.pop(name, None), {})
    _store().update(TOOLS_KEY, lambda d: d.get(name, {}).update(needs_signin=True), {})
    return public(get_server(name))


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
        tools, info = _rt().submit(_rt().run(spec, list_all), _connect_timeout(name) + 60)
        entry["tools"] = [_tool_entry(t) for t in tools]
        if info is not None:
            entry["server_info"] = {"name": getattr(info, "name", ""), "version": getattr(info, "version", "")}
    except Exception as e:  # noqa: BLE001
        from . import security

        old = (_store().get(TOOLS_KEY, {}) or {}).get(name) or {}
        entry["tools"] = old.get("tools", [])  # keep the last good list
        entry["error"] = security.redact(_explain(e, name))[:600]
        entry["needs_signin"] = _is_signin_error(e)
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
            "destructive": bool(ann and getattr(ann, "destructive_hint", False)),
            **({"intent": intent} if (intent := _intent_meta(t)) else {})}


def _intent_meta(t) -> dict | None:
    """How a tool asks to be understood without a model: `_meta["argus/intent"]` (examples and argument types).
    Only used for matching requests to tools (argus/understand), never shown to a model, and size-capped."""
    meta = getattr(t, "meta", None) or getattr(t, "_meta", None)
    if hasattr(meta, "model_dump"):
        meta = meta.model_dump()
    spec = meta.get("argus/intent") if isinstance(meta, dict) else None
    if not isinstance(spec, dict):
        return None
    examples = [str(e)[:200] for e in (spec.get("examples") or []) if isinstance(e, str)][:24]
    slots = {str(k)[:64]: str(v)[:16] for k, v in list((spec.get("slots") or {}).items())[:30] if isinstance(v, str)}
    defaults = {str(k)[:64]: v for k, v in list((spec.get("defaults") or {}).items())[:10] if isinstance(v, (str, int, float, bool))}
    return {"examples": examples, "slots": slots, "defaults": defaults} if examples or slots else None


def _explain(e: BaseException, name: str | None = None) -> str:
    if isinstance(e, BaseExceptionGroup):  # anyio task groups wrap the real error
        inner = [x for x in e.exceptions]
        if inner:
            return _explain(inner[0], name)
    msg = str(e) or type(e).__name__
    if isinstance(e, NeedsSignIn):
        return msg
    if type(e).__name__ in ("OAuthFlowError", "OAuthTokenError", "OAuthRegistrationError"):
        return (f"Signing in to the server didn't work ({msg}). If it needs a token instead, add it as a header; "
                "if it needs an OAuth app you registered yourself, give its client ID.")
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
