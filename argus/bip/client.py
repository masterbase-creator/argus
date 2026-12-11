"""BIP Python SDK. Argus' own browser tools use it; so can your scripts:

    from argus.bip.client import BIP

    bip = BIP(agent="my-script")              # finds (or starts) the host for this Argus install
    s = bip.create(task="price check", profile="default")
    print(bip.act(s["id"], "open", url="https://example.com")["text"])
    print(bip.act(s["id"], "observe", mode="network")["text"])
    bip.handoff(s["id"], to="research")       # another agent continues, signed in, where you left off
    bip.close(s["id"])

Each act() returns {"ok", "text", "step", "url"}; text is the page as a numbered snapshot (or what you asked for).
Errors you should tell a user about (busy, paused, unknown session) raise BipError with a readable message.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import httpx

from .engine import BipError
from .host import host_file


class BIP:
    def __init__(self, agent: str = "owner", data_dir: str | None = None, autostart: bool = True):
        from .. import skills

        self.agent = agent or "owner"
        self.data = Path(data_dir or skills._cfg()["data_dir"])
        self.autostart = autostart
        self._conn: tuple[str, str] | None = None

    # ------------------------------------------------------------------ connection
    def _read(self) -> tuple[str, str] | None:
        try:
            h = json.loads(host_file(self.data).read_text())
            return f"http://127.0.0.1:{int(h['port'])}", str(h["token"])
        except (OSError, ValueError, KeyError):
            return None

    def _alive(self, conn) -> bool:
        try:
            return httpx.get(conn[0] + "/health", headers={"Authorization": f"Bearer {conn[1]}"}, timeout=2).status_code == 200
        except httpx.HTTPError:
            return False

    def connect(self) -> tuple[str, str]:
        if self._conn and self._alive(self._conn):
            return self._conn
        conn = self._read()
        if conn and self._alive(conn):
            self._conn = conn
            return conn
        if not self.autostart:
            raise BipError("The browser host isn't running. Start it with: argus bip serve")
        from .. import runtime

        lock_path = self.data / "bip" / "start.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            runtime.lock(fd)  # one starter at a time; the others find the host it started
            conn = self._read()
            if not (conn and self._alive(conn)):
                log = open(self.data / "bip" / "host.log", "ab")
                env = {**os.environ, "ARGUS_DATA_DIR": str(self.data)}
                subprocess.Popen(runtime.argus_cmd("bip", "serve"), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 env=env, **runtime.detach())
                for _ in range(150):
                    time.sleep(0.2)
                    conn = self._read()
                    if conn and self._alive(conn):
                        break
                else:
                    raise BipError("The browser host didn't start. See " + str(self.data / "bip" / "host.log"))
        finally:
            runtime.unlock(fd)
            os.close(fd)
        self._conn = conn
        return conn

    def _req(self, method: str, path: str, body: dict | None = None, timeout: float = 150, raw: bool = False, **params):
        base, token = self.connect()
        headers = {"Authorization": f"Bearer {token}", "X-Argus-Agent": self.agent}
        try:
            r = httpx.request(method, base + path, json=body, params=params or None, headers=headers, timeout=timeout)
        except httpx.HTTPError as e:
            self._conn = None
            raise BipError(f"Couldn't reach the browser host ({type(e).__name__}).") from None
        if raw:
            return r
        if r.status_code >= 400:
            try:
                msg = r.json().get("error", r.text)
            except ValueError:
                msg = r.text
            raise BipError(str(msg)[:600])
        return r.json() if r.content else None

    # ------------------------------------------------------------------ API
    def health(self) -> dict:
        return self._req("GET", "/health")

    def metrics(self) -> dict:
        return self._req("GET", "/metrics")

    def usage(self, days: int = 30) -> dict:
        return self._req("GET", "/usage", days=days)

    def sessions(self, all: bool = False) -> list[dict]:
        return self._req("GET", "/sessions", all=str(all).lower())

    def session(self, sid: str) -> dict:
        return self._req("GET", f"/sessions/{sid}")

    def create(self, name: str = "", profile: str = "default", engine: str = "", headless: bool | None = None,
               task: str = "") -> dict:
        return self._req("POST", "/sessions", {"owner": self.agent, "name": name, "profile": profile, "engine": engine,
                                               "headless": headless, "task": task})

    def mine(self, create: bool = True, task: str = "") -> dict | None:
        """This agent's current session: the one it holds or owns and used last; a new one if none."""
        own = [s for s in self.sessions() if s["holder"] == self.agent or (s["owner"] == self.agent and not s["lease_left"])]
        if own:
            return max(own, key=lambda s: s["last_used"])
        return self.create(task=task) if create else None

    def act(self, sid: str, action: str, **args) -> dict:
        return self._req("POST", f"/sessions/{sid}/act", {"action": action, "args": args})

    def _op(self, sid: str, op: str, **body) -> dict:
        return self._req("POST", f"/sessions/{sid}/{op}", body)

    def suspend(self, sid: str) -> dict:
        return self._op(sid, "suspend")

    def resume(self, sid: str) -> dict:
        return self._op(sid, "resume")

    def close(self, sid: str, save_profile: bool = True) -> dict:
        return self._op(sid, "close", save_profile=save_profile)

    def release(self, sid: str) -> dict:
        return self._op(sid, "release")

    def handoff(self, sid: str, to: str, note: str = "") -> dict:
        return self._op(sid, "handoff", to=to, note=note)

    def pause(self, sid: str) -> dict:
        return self._op(sid, "pause")

    def take_over(self, sid: str) -> dict:
        return self._op(sid, "takeover")

    def hand_back(self, sid: str) -> dict:
        return self._op(sid, "handback")

    def human_input(self, sid: str, **event) -> dict:
        return self._op(sid, "input", **event)

    def replay(self, sid: str, profile: str = "") -> dict:
        return self._op(sid, "replay", profile=profile)

    def events(self, sid: str, since: int = 0) -> list[dict]:
        return self._req("GET", f"/sessions/{sid}/events", since=since)

    def frame(self, sid: str) -> tuple[bytes | None, dict]:
        r = self._req("GET", f"/sessions/{sid}/frame", raw=True, timeout=20)
        if r.status_code >= 400:
            raise BipError(r.json().get("error", "no frame"))
        info = json.loads(r.headers.get("x-session") or "{}")
        return (r.content if r.status_code == 200 else None), info

    def frame_file(self, sid: str, name: str) -> bytes | None:
        r = self._req("GET", f"/sessions/{sid}/frames/{name}", raw=True, timeout=20)
        return r.content if r.status_code == 200 else None

    def ref_meta(self, sid: str, ref: int) -> dict | None:
        return self._req("GET", f"/sessions/{sid}/ref/{int(ref)}", timeout=10)

    def element_at(self, sid: str, x: float, y: float) -> dict | None:
        return self._req("GET", f"/sessions/{sid}/element", x=x, y=y, timeout=10)

    def element_focused(self, sid: str) -> dict | None:
        return self._req("GET", f"/sessions/{sid}/element", focused="true", timeout=10)

    def profiles(self) -> list[dict]:
        return self._req("GET", "/profiles")

    def forget_profile(self, name: str) -> dict:
        return self._req("DELETE", f"/profiles/{name}")

    def live_url(self, sid: str) -> str:
        base, token = self.connect()
        return base.replace("http", "ws", 1) + f"/sessions/{sid}/live?token={token}"


def running(data_dir: str | None = None) -> bool:
    """Is a host up for this install? (Never starts one.)"""
    return BIP(autostart=False, data_dir=data_dir)._read() is not None and \
        BIP(autostart=False, data_dir=data_dir)._alive(BIP(autostart=False, data_dir=data_dir)._read())
