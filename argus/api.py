"""OpenAI-compatible endpoint so any app (Open WebUI, LibreChat, Cursor, scripts...) can use Argus
with all its skills:  `argus-api` -> http://127.0.0.1:8765/v1  model "argus" or "argus:<persona>".

Hardening:
  * Bearer token required on every request (random, stored encrypted; `argus-api --show-token`).
  * Host header allow-list, which blocks DNS-rebinding attacks from malicious websites.
  * Request body cap and a simple rate limit.
  * No CORS headers, so browsers will not hand responses to other origins.
  * Tools whose policy is "ask" are denied (an HTTP client cannot be asked) unless api_allow_ask_tools.
"""

from __future__ import annotations

import json
import secrets
import time
import uuid
from collections import deque

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import skills
from .agent import Agent
from .config import load_config
from .personas import list_personas

CFG = load_config()
skills.configure(CFG)
app = FastAPI(title="Argus", docs_url=None, redoc_url=None, openapi_url=None)
app.state.allowed_hosts = {"127.0.0.1:8765", "localhost:8765", "[::1]:8765"}
app.state.token = None
MAX_BODY = 4_000_000
_hits: deque = deque()


def _token() -> str:
    if app.state.token is None:
        app.state.token = skills.store().secret("api_token")
    return app.state.token


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.headers.get("host", "") not in app.state.allowed_hosts:
        return JSONResponse({"error": "host not allowed"}, status_code=421)
    auth = request.headers.get("authorization", "")
    if not secrets.compare_digest(auth.encode(), f"Bearer {_token()}".encode()):
        return JSONResponse({"error": "missing or invalid bearer token"}, status_code=401)
    if int(request.headers.get("content-length") or 0) > MAX_BODY:
        return JSONResponse({"error": "request too large"}, status_code=413)
    now = time.monotonic()
    while _hits and now - _hits[0] > 60:
        _hits.popleft()
    if len(_hits) >= int(CFG.get("api_rate_per_minute", 60)):
        return JSONResponse({"error": "rate limited"}, status_code=429)
    _hits.append(now)
    return await call_next(request)


@app.get("/v1/models")
def models():
    ids = ["argus"] + [f"argus:{p}" for p in list_personas(CFG.get("personas"))]
    return {"object": "list", "data": [{"id": i, "object": "model", "owned_by": "argus"} for i in ids]}


def _text(content) -> str:
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return content if isinstance(content, str) else ""


@app.post("/v1/chat/completions")
async def chat(req: Request):
    raw = await req.body()
    if len(raw) > MAX_BODY:
        return JSONResponse({"error": "request too large"}, status_code=413)
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    _, _, persona = str(body.get("model") or "argus").partition(":")
    allow_ask = bool(CFG.get("api_allow_ask_tools"))
    agent = Agent({**CFG, "persona": persona or CFG["persona"]}, approver=(lambda *a: True) if allow_ask else None)
    msgs = [m for m in body.get("messages", []) if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
    if not msgs:
        return JSONResponse({"error": "no messages"}, status_code=400)
    last = msgs.pop()
    if agent.is_claude_code and msgs:
        transcript = "\n".join(f"{m['role']}: {_text(m.get('content'))}" for m in msgs)
        prompt = f"Conversation so far:\n{transcript}\n\nuser: {_text(last.get('content'))}"
    else:
        # client-supplied history is treated as text only (no tool messages, no images)
        agent.messages = [{"role": m["role"], "content": _text(m.get("content"))} for m in msgs]
        prompt = _text(last.get("content"))
    cid, created, model = f"chatcmpl-{uuid.uuid4().hex[:12]}", int(time.time()), str(body.get("model", "argus"))

    def events():
        for ev in agent.chat(prompt):
            if ev["type"] == "text":
                yield ev["text"]
            elif ev["type"] == "tool_call" and body.get("show_tools", True):
                yield f"\n> ⚙ {ev['name']}\n\n"
            elif ev["type"] == "blocked":
                yield f"\n> ⛔ {ev['name']}: {ev['reason']}\n\n"
            elif ev["type"] == "error":
                yield f"\n[error] {ev['text']}\n"

    if body.get("stream"):
        def sse():
            for piece in events():
                chunk = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                         "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}
                yield f"data: {json.dumps(chunk)}\n\n"
            end = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                   "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            yield f"data: {json.dumps(end)}\n\ndata: [DONE]\n\n"
        return StreamingResponse(sse(), media_type="text/event-stream")

    text = "".join(events())
    return {"id": cid, "object": "chat.completion", "created": created, "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="argus-api")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--show-token", action="store_true", help="print the bearer token and exit")
    ap.add_argument("--allow-host", action="append", default=[], help="extra Host header value to accept")
    a = ap.parse_args()
    if a.show_token:
        print(_token())
        return
    hosts = {f"127.0.0.1:{a.port}", f"localhost:{a.port}", f"[::1]:{a.port}", *a.allow_host}
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"⚠ Exposing Argus on {a.host}. Anyone on that network who has the token can use your assistant.")
        hosts.add(f"{a.host}:{a.port}")
    app.state.allowed_hosts = hosts
    print(f"Argus API on http://{a.host}:{a.port}/v1 - token: `argus-api --show-token`")
    uvicorn.run(app, host=a.host, port=a.port, server_header=False)


if __name__ == "__main__":
    main()
