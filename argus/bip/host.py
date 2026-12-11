"""The BIP host: one process per Argus install that owns every browser and session. Everything else (the web app,
chat tool servers, team runs, your scripts through the SDK) is a client of its local API.

    argus bip serve        # started automatically by the first client that needs a browser

Listens on 127.0.0.1 on a random port. The port and a random token are in <data>/bip/host.json (readable only by
you); every request needs `Authorization: Bearer <token>`. Agents say who they are with `X-Argus-Agent`.
Stops by itself after `browser.idle_minutes` (default 30) with no live sessions and no requests.

REST (JSON):
    GET  /health                          GET  /metrics            GET /usage?days=30
    GET  /sessions                        POST /sessions {owner,name,profile,engine,headless,task}
    GET  /sessions/{id}                   POST /sessions/{id}/act {action, args}  -> {ok, text, step, url}
    POST /sessions/{id}/suspend|resume|close|release|pause|takeover|handback
    POST /sessions/{id}/handoff {to, note}
    GET  /sessions/{id}/events?since=N    GET  /sessions/{id}/frames/{0001.jpg}
    GET  /sessions/{id}/frame (live JPEG; X-Session header carries status)
    POST /sessions/{id}/input {type: click|scroll|key|type|open|back, ...}   (only while taken over)
    POST /sessions/{id}/replay            GET  /sessions/{id}/element?x=&y= | ?focused=1
    GET  /profiles                        DELETE /profiles/{name}
WebSocket:
    /sessions/{id}/live?token=...        frames (binary JPEG) and status (JSON) ~5 per second; send the same input
                                          messages as POST /input
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import secrets
import socket
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response

from .engine import BipError, Engine


def host_file(data_dir: str | Path) -> Path:
    return Path(data_dir) / "bip" / "host.json"


def build_app(engine: Engine, token: str, idle_minutes: float = 30):

    state = {"last": time.time()}

    async def idle_watch():
        while True:
            await asyncio.sleep(30)
            live = any(s.status in ("active", "paused", "taken_over") for s in engine.sessions.values())
            if not live and time.time() - state["last"] > idle_minutes * 60:
                await engine.stop()
                os._exit(0)
            engine._save_usage()

    @asynccontextmanager
    async def lifespan(app):
        await engine.start()
        task = asyncio.create_task(idle_watch())
        yield
        task.cancel()
        await engine.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def authed(value: str) -> bool:
        return hmac.compare_digest((value or "").encode(), f"Bearer {token}".encode())

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if not authed(request.headers.get("authorization", "")):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        state["last"] = time.time()
        try:
            return await call_next(request)
        except BipError as e:
            return JSONResponse({"error": str(e)}, status_code=409)

    def agent(request: Request) -> str:
        return (request.headers.get("x-argus-agent") or "owner")[:60]

    async def body(request: Request) -> dict:
        try:
            data = await request.json()
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def err(e: Exception, code=409):
        return JSONResponse({"error": str(e)}, status_code=code)

    @app.get("/health")
    async def health():
        return {"ok": True, "pid": os.getpid(), "sessions": len(engine.sessions)}

    @app.get("/metrics")
    async def metrics():
        return engine.metrics()

    @app.get("/usage")
    async def usage(days: int = 30):
        return engine.usage_report(days)

    @app.get("/sessions")
    async def sessions(all: bool = False):
        return [s.info() for s in sorted(engine.sessions.values(), key=lambda s: -s.last_used)
                if all or s.status != "closed"]

    @app.post("/sessions")
    async def create(request: Request):
        b = await body(request)
        try:
            s = await engine.create(b.get("owner") or agent(request), name=str(b.get("name") or ""),
                                    profile=str(b.get("profile", "default") or ""), engine=str(b.get("engine") or ""),
                                    headless=b.get("headless"), task=str(b.get("task") or ""))
        except BipError as e:
            return err(e)
        return s.info()

    @app.get("/sessions/{sid}")
    async def one(sid: str):
        try:
            return engine.find(sid).info()
        except BipError as e:
            return err(e, 404)

    @app.post("/sessions/{sid}/act")
    async def act(sid: str, request: Request):
        b = await body(request)
        try:
            return await engine.act(sid, agent(request), str(b.get("action", "")), b.get("args") or {})
        except BipError as e:
            return err(e)

    @app.post("/sessions/{sid}/{op}")
    async def op(sid: str, op: str, request: Request):
        b = await body(request)
        who = agent(request)
        try:
            if op == "suspend":
                return await engine.suspend(sid, reason=str(b.get("reason") or "asked"))
            if op == "resume":
                s = engine.find(sid)
                await engine._make_live(s)
                return s.info()
            if op == "close":
                return await engine.close(sid, save_profile=bool(b.get("save_profile", True)))
            if op == "release":
                return await engine.release(sid, who)
            if op == "handoff":
                return await engine.handoff(sid, who, str(b.get("to") or "owner"), str(b.get("note") or ""))
            if op in ("pause", "takeover", "handback"):
                return await engine.set_status(sid, {"pause": "paused", "takeover": "taken_over", "handback": "active"}[op], who)
            if op == "input":
                return await engine.human_input(sid, b)
            if op == "replay":
                return await engine.replay(sid, who, profile=str(b.get("profile") or ""))
        except BipError as e:
            return err(e)
        except Exception as e:
            return err(f"{type(e).__name__}: {str(e)[:300]}", 500)
        return err("unknown operation", 404)

    @app.get("/sessions/{sid}/events")
    async def events(sid: str, since: int = 0):
        try:
            return engine.events(sid, since)
        except BipError as e:
            return err(e, 404)

    @app.get("/sessions/{sid}/frames/{name}")
    async def frame_file(sid: str, name: str):
        p = engine.frame_path(sid, name)
        if not p:
            return err("not found", 404)
        return Response(p.read_bytes(), media_type="image/jpeg")

    @app.get("/sessions/{sid}/frame")
    async def frame(sid: str):
        try:
            data, info = await engine.frame(sid)
        except BipError as e:
            return err(e, 404)
        headers = {"X-Session": json.dumps(info, default=str)[:4000], "Cache-Control": "no-store"}
        if data is None:
            return Response(status_code=204, headers=headers)
        return Response(data, media_type="image/jpeg", headers=headers)

    @app.get("/sessions/{sid}/element")
    async def element(sid: str, x: float = 0, y: float = 0, focused: bool = False):
        try:
            return (await engine.element_focused(sid)) if focused else (await engine.element_at(sid, x, y))
        except Exception:
            return None

    @app.get("/sessions/{sid}/ref/{ref}")
    async def ref_meta(sid: str, ref: int):
        s = engine.sessions.get(sid)
        return (s.refs.get(ref) if s else None) or None

    @app.get("/profiles")
    async def profiles():
        return engine.profiles()

    @app.delete("/profiles/{name}")
    async def forget(name: str):
        return {"forgotten": engine.forget_profile(name)}

    @app.websocket("/sessions/{sid}/live")
    async def live(ws: WebSocket, sid: str):
        if not hmac.compare_digest((ws.query_params.get("token") or "").encode(), token.encode()):
            await ws.close(code=4401)
            return
        await ws.accept()

        async def reader():
            while True:
                msg = await ws.receive_json()
                try:
                    await engine.human_input(sid, msg)
                except BipError as e:
                    await ws.send_json({"error": str(e)})

        rt = asyncio.create_task(reader())
        try:
            last = None
            while True:
                state["last"] = time.time()
                data, info = await engine.frame(sid)
                if data is not None and data is not last:
                    await ws.send_bytes(data)
                    last = data
                await ws.send_json({"session": info})
                await asyncio.sleep(0.2)
        except (WebSocketDisconnect, BipError, RuntimeError):
            pass
        finally:
            rt.cancel()

    return app


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve(data_dir: str | None = None) -> None:
    """Run the host in this process until it goes idle (or is stopped)."""
    import uvicorn

    from .. import skills

    cfg = skills._cfg()
    data = Path(data_dir or cfg["data_dir"])
    engine = Engine(data, cfg, skills.store())
    token, port = secrets.token_urlsafe(32), _free_port()
    hf = host_file(data)
    hf.parent.mkdir(parents=True, exist_ok=True)
    tmp = hf.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"port": port, "token": token, "pid": os.getpid(), "started": time.time()}, f)
    os.replace(tmp, hf)
    idle = float(engine.bcfg.get("idle_minutes", 30))
    try:
        uvicorn.run(build_app(engine, token, idle), host="127.0.0.1", port=port, log_level="warning",
                    server_header=False)
    finally:
        try:
            if json.loads(hf.read_text()).get("pid") == os.getpid():
                hf.unlink()
        except (OSError, json.JSONDecodeError):
            pass


if __name__ == "__main__":
    serve(sys.argv[1] if len(sys.argv) > 1 else None)
