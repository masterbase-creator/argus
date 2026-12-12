"""One keychain prompt per launch, not one per process.

Argus runs as several processes: the window and web server, the browser host, team runs and the tool server Claude
Code starts. Each one used to read the data key from the macOS keychain, and macOS asks for your password every
time a process reads it (unless you chose "Always Allow", which an unsigned app only keeps until its next update).

Now the first Argus process that unlocks the key shares it with the others over a private local socket:

* the socket lives in the data folder (0700) and is itself 0600, so only your user account can reach it;
* the agent answers only a process running the very same program as itself (it looks up the connecting process's
  executable through the kernel and compares it with its own), so another app can't ask it for the key;
* it serves only the key of its own data folder, and only while that Argus process runs.

macOS and Linux only; Windows' Credential Locker never prompts, so there is nothing to share.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import socket
import struct
import sys
import threading
from pathlib import Path

_SERVED: dict[str, str] = {}
_STARTED: set[str] = set()
_LOCK = threading.Lock()
MAX_PATH = 100  # unix socket paths are limited to about 104 bytes on macOS


def supported() -> bool:
    return sys.platform == "darwin" or sys.platform.startswith("linux")


def sock_path(data_dir: Path) -> Path:
    return Path(data_dir) / "run" / "key.sock"


def _exe_of(pid: int) -> str | None:
    """The executable a process runs, from the kernel (not from anything the process says)."""
    try:
        if sys.platform == "darwin":
            lib = ctypes.CDLL(ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib")
            buf = ctypes.create_string_buffer(4096)
            n = lib.proc_pidpath(int(pid), buf, ctypes.c_uint32(4096))
            return os.path.realpath(buf.value[:n].decode()) if n > 0 else None
        return os.path.realpath(os.readlink(f"/proc/{int(pid)}/exe"))
    except Exception:
        return None


def _peer_pid(conn: socket.socket) -> int | None:
    try:
        if sys.platform == "darwin":
            return struct.unpack("i", conn.getsockopt(0, 0x002, 4))[0]  # SOL_LOCAL, LOCAL_PEERPID
        pid, _uid, _gid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        return pid
    except Exception:
        return None


def same_program(conn: socket.socket) -> bool:
    mine, pid = _exe_of(os.getpid()), _peer_pid(conn)
    return bool(mine and pid and _exe_of(pid) == mine)


def _serve(srv: socket.socket, account: str) -> None:
    while True:
        try:
            conn, _ = srv.accept()
        except OSError:
            return
        with conn:
            try:
                conn.settimeout(2)
                asked = conn.recv(1024).decode(errors="replace").strip()
                if asked == account and same_program(conn):
                    conn.sendall((_SERVED.get(account, "") + "\n").encode())
            except OSError:
                pass


def serve(data_dir: Path, account: str, raw: str) -> bool:
    """Share the unlocked key with this program's other processes (started once per data folder)."""
    if not supported():
        return False
    path = sock_path(data_dir)
    if len(str(path)) > MAX_PATH:
        return False
    with _LOCK:
        _SERVED[account] = raw
        if account in _STARTED:
            return True
        try:
            path.parent.mkdir(mode=0o700, exist_ok=True)
            os.chmod(path.parent, 0o700)
            if path.exists():
                if fetch(data_dir, account, timeout=0.3):  # another Argus process already shares it
                    return False
                path.unlink()
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            old = os.umask(0o177)
            try:
                srv.bind(str(path))
            finally:
                os.umask(old)
            os.chmod(path, 0o600)
            srv.listen(8)
        except OSError:
            return False
        _STARTED.add(account)
        threading.Thread(target=_serve, args=(srv, account), name="argus-key-agent", daemon=True).start()
        return True


def fetch(data_dir: Path, account: str, timeout: float = 1.0) -> str | None:
    """The key from a running Argus process of this same program, or None (then the keychain is asked)."""
    if not supported():
        return None
    path = sock_path(data_dir)
    if len(str(path)) > MAX_PATH or not path.exists():
        return None
    try:
        st = path.stat()
        if st.st_uid != os.getuid() or (st.st_mode & 0o077):
            return None  # not ours, or readable by others: don't trust it
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(timeout)
            c.connect(str(path))
            c.sendall((account + "\n").encode())
            data = b""
            while not data.endswith(b"\n") and len(data) < 4096:
                chunk = c.recv(4096)
                if not chunk:
                    break
                data += chunk
        raw = data.decode().strip()
        return raw or None
    except OSError:
        return None
