"""Platform and packaging differences in one place: macOS, Linux, Windows, and the one-click desktop app.

The desktop app is a single PyInstaller bundle. It has no separate `python` or `argus` programs, so the bundle's own
executable plays every role: `Argus` opens the web app, `Argus team start` runs the team, `Argus --argus-mcp` is the
MCP server and `Argus --argus-python -I -` behaves like a Python interpreter (used by the code sandbox).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
WINDOWS = sys.platform == "win32"


def utf8_console() -> None:
    """Print emoji and any language safely: a Windows console defaults to cp1252, where printing 👁 crashes the app."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and (stream.encoding or "").lower().replace("-", "") != "utf8":
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
PY_FLAG = "--argus-python"
MCP_FLAG = "--argus-mcp"


def python_cmd() -> list[str]:
    """The command that starts a Python interpreter (in the desktop app: the bundle itself, in Python mode)."""
    return [sys.executable, PY_FLAG] if FROZEN else [sys.executable]


def argus_cmd(*args: str) -> list[str]:
    """The command that runs the `argus` CLI with these arguments."""
    if FROZEN:
        return [sys.executable, *args]
    exe = Path(sys.executable).parent / ("argus.exe" if WINDOWS else "argus")
    return [str(exe), *args] if exe.exists() else [sys.executable, "-m", "argus.cli", *args]


def mcp_cmd() -> tuple[str, list[str]]:
    """Command and arguments for the Argus MCP server (given to Claude Code)."""
    return (sys.executable, [MCP_FLAG]) if FROZEN else (sys.executable, ["-m", "argus.mcp_server"])


def detach() -> dict:
    """Popen arguments that start a process in its own session or process group, so it outlives the parent."""
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {"start_new_session": True}


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill a process started with detach() and, on macOS and Linux, everything it started."""
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=15)
        else:
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass


def lock(fd: int, blocking: bool = True) -> None:
    """Exclusive lock on an open file descriptor. Raises BlockingIOError when not blocking and it's taken."""
    if WINDOWS:
        import msvcrt
        import time

        os.lseek(fd, 0, os.SEEK_SET)
        while True:
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if not blocking:
                    raise BlockingIOError("locked") from None
                time.sleep(0.05)
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))


def unlock(fd: int) -> None:
    if WINDOWS:
        import msvcrt

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        return
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_UN)


def open_browser(url: str) -> None:
    if sys.platform == "darwin":
        subprocess.run(["open", url], check=False)
    else:
        import webbrowser

        webbrowser.open(url)


def is_our_process(pid: int, needle: str) -> bool:
    """True if process `pid` is running and its command line contains `needle` (so we only ever signal our own)."""
    try:
        if WINDOWS:
            ps = f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=15).stdout
        else:
            out = subprocess.run(["ps", "-p", str(int(pid)), "-o", "command="], capture_output=True, text=True).stdout
        return needle in out
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


def gui_path() -> None:
    """Apps opened from Finder, the Start menu or a desktop launcher get a minimal PATH. Add the usual places where
    `claude`, `docker` and `ollama` live, so Argus finds them like it does from a terminal."""
    home = Path.home()
    extra = [home / ".local/bin", home / ".claude/local", home / ".npm-global/bin", Path("/opt/homebrew/bin"),
             Path("/usr/local/bin"), Path("/Applications/Docker.app/Contents/Resources/bin"), home / ".docker/bin"]
    if WINDOWS:
        appdata = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        extra = [appdata / "npm", local / "Programs/Ollama", Path(r"C:\Program Files\Docker\Docker\resources\bin"), home / ".local/bin"]
    have = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(dict.fromkeys([*have, *(str(p) for p in extra if p.is_dir())]))


def python_main(argv: list[str]) -> None:
    """Act like `python [-I] [-S] [-u] (-c CODE | - | FILE) [args...]` (the desktop app's stand-in interpreter)."""
    import runpy

    args = list(argv)
    while args and args[0] in ("-I", "-S", "-u", "-B", "-E", "-s"):
        if args[0] == "-u":
            os.environ["PYTHONUNBUFFERED"] = "1"
        args.pop(0)
    if args and args[0] == "-c":
        code, rest = args[1], args[2:]
        sys.argv = ["-c", *rest]
        exec(compile(code, "<string>", "exec"), {"__name__": "__main__"})
    elif not args or args[0] == "-":
        sys.argv = ["-", *args[1:]]
        exec(compile(sys.stdin.read(), "<stdin>", "exec"), {"__name__": "__main__"})
    else:
        sys.argv = args
        runpy.run_path(args[0], run_name="__main__")
