"""Approval bridge: lets Claude Code's permission prompt reach *you*.

When Argus drives Claude Code (`claude -p`), Claude Code calls Argus' MCP tool `approve_tool_use` (registered via
--permission-prompt-tool) before any tool that isn't pre-approved. That MCP tool runs in a child process, so it
forwards the question here: a tiny HTTP listener on 127.0.0.1, random port, random bearer token, alive for one
turn only. The answer comes from the same approver as everywhere else (terminal prompt or web approval card).
"""

from __future__ import annotations

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable


class ApprovalBridge:
    def __init__(self, decide: Callable[[str, dict], "bool | str"]):
        self.token = secrets.token_urlsafe(32)
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # keep the terminal quiet
                pass

            def do_POST(self):
                self.close_connection = True
                length = min(int(self.headers.get("Content-Length") or 0), 1_000_000)
                raw = self.rfile.read(length)  # always drain the body so the client sees a clean response
                auth = self.headers.get("Authorization", "")
                if not secrets.compare_digest(auth.encode(), f"Bearer {bridge.token}".encode()):
                    self.send_response(401)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                try:
                    body = json.loads(raw or b"{}")
                    answer = decide(str(body.get("tool_name", "")), body.get("input") or {})
                except Exception:
                    answer = False
                # True = allow; a string = refused with that explanation (e.g. "queued for the owner as #12")
                data = json.dumps({"allow": answer is True, "message": answer if isinstance(answer, str) else ""}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/approve"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
