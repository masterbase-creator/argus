"""Sandboxed code execution. Code the model writes never runs with your normal permissions.

Backends, picked by `sandbox: auto` in this order:
  docker   - container with no network, read-only root, all capabilities dropped, non-root user,
             memory/CPU/process limits. Strongest isolation. Needs a running Docker daemon.
  seatbelt - macOS sandbox-exec: no network, home folder unreadable (except the workspace), writes only to
             the workspace, Keychain services blocked.
  bwrap    - Linux bubblewrap: all namespaces unshared, only system dirs read-only plus the workspace.
If none is available, execution is refused unless `allow_unsandboxed: true`.
Every backend also gets a scrubbed environment (no API keys), CPU/file-size/open-file limits, its own
process group, and a hard timeout.
"""

from __future__ import annotations

import functools
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from . import runtime


ARGUS_CONTEXT = "colima-argus"   # dedicated Colima VM: `argus sandbox start`


@functools.lru_cache(maxsize=8)
def _context_ok(ctx: str) -> bool:
    try:
        return subprocess.run(["docker", "--context", ctx, "info", "--format", "{{.ServerVersion}}"],
                              capture_output=True, timeout=8).returncode == 0
    except Exception:
        return False


def docker_base(cfg: dict | None = None) -> list[str]:
    """`docker` pinned to Argus' own VM when it is up, so sandbox containers never land next to your other work."""
    ctx = (cfg or {}).get("docker_context", ARGUS_CONTEXT)
    if ctx and _context_ok(ctx):
        return ["docker", "--context", ctx]
    return ["docker"]


@functools.lru_cache(maxsize=1)
def _default_docker_ok() -> bool:
    try:
        return subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True,
                              timeout=8).returncode == 0
    except Exception:
        return False


def docker_available(cfg: dict | None = None) -> bool:
    if not shutil.which("docker"):
        return False
    ctx = (cfg or {}).get("docker_context", ARGUS_CONTEXT)
    if ctx and _context_ok(ctx):
        return True
    return not (cfg or {}).get("docker_context_required") and _default_docker_ok()


def pick_backend(cfg: dict) -> str:
    want = cfg.get("sandbox", "auto")
    if want != "auto":
        return want
    if docker_available(cfg):
        return "docker"
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return "seatbelt"
    if sys.platform.startswith("linux") and shutil.which("bwrap"):
        return "bwrap"
    return "none"


def _sb_quote(p: str) -> str:
    return '"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"'


def seatbelt_profile(workspace: Path) -> str:
    home = str(Path.home().resolve())
    ws = str(workspace.resolve())
    readable = {str(Path(sys.prefix).resolve()), str(Path(sys.base_prefix).resolve()),
                str(Path(sys.executable).resolve().parent.parent), ws}
    reads = " ".join(f"(subpath {_sb_quote(p)})" for p in sorted(readable))
    return f"""(version 1)
(allow default)
(deny network*)
(deny file-read-data (subpath {_sb_quote(home)}) (subpath "/Volumes") (subpath "/private/var/root"))
(allow file-read-data {reads})
(deny file-write*)
(allow file-write* (subpath {_sb_quote(ws)}) (literal "/dev/null") (literal "/dev/zero") (regex #"^/dev/tty") (regex #"^/dev/fd/"))
(deny file-write* (subpath {_sb_quote(ws + "/.skills")}))
(deny mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd")
      (global-name "com.apple.secd") (global-name "com.apple.trustd") (global-name "com.apple.pasteboard.1")
      (global-name-regex #"^com\\.apple\\.security\\."))
(deny process-exec (literal "/usr/bin/security") (literal "/usr/bin/osascript") (literal "/usr/bin/open")
      (literal "/usr/bin/pbcopy") (literal "/usr/bin/pbpaste") (literal "/usr/sbin/screencapture"))
"""


def _skills_dir(workspace: Path) -> Path | None:
    """Agent skills (agentskills.py) live in the workspace's .skills folder. Code may read and run them, never change them."""
    p = workspace.resolve() / ".skills"
    return p if p.is_dir() else None


def _skills_mounts(workspace: Path) -> list[str]:
    skills = _skills_dir(workspace)
    if not skills:
        return []
    # Read-only at /skills, and the writable /work/.skills path is covered by an empty read-only tmpfs.
    return ["-v", f"{skills}:/skills:ro", "--tmpfs", "/work/.skills:ro,size=4k"]


# Resource limits are set by a fresh, single-threaded Python that then execs the sandbox. Doing it in a preexec_fn
# instead runs Python code in a fork of this (multithreaded) process, which can deadlock or crash the child.
_LIMITS_SHIM = (
    "import os, resource, sys\n"
    "cpu = int(sys.argv[1])\n"
    "for lim, val in ((resource.RLIMIT_CPU, cpu + 1), (resource.RLIMIT_FSIZE, 200 * 1024 * 1024),\n"
    "                 (resource.RLIMIT_NOFILE, 256), (resource.RLIMIT_CORE, 0)):\n"
    "    try:\n"
    "        resource.setrlimit(lim, (val, val))\n"
    "    except (ValueError, OSError):\n"
    "        pass\n"
    "os.execvp(sys.argv[2], sys.argv[2:])\n"
)


def _docker_user() -> str:
    """Run as you inside the container (files it writes stay yours). Windows has no uid; Docker Desktop maps it."""
    return "1000:1000" if runtime.WINDOWS else f"{os.getuid()}:{os.getgid()}"


def _with_limits(cmd: list[str], cpu_seconds: int) -> list[str]:
    if runtime.WINDOWS:  # no rlimits on Windows; there the sandbox is Docker, which has its own limits
        return cmd
    return [*runtime.python_cmd(), "-I", "-S", "-c", _LIMITS_SHIM, str(cpu_seconds), *cmd]


def _clean_env(workspace: Path) -> dict:
    tmp = workspace / ".tmp"
    tmp.mkdir(exist_ok=True)
    return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(workspace), "TMPDIR": str(tmp), "LANG": "en_US.UTF-8",
            "MPLCONFIGDIR": str(tmp), "PYTHONDONTWRITEBYTECODE": "1", "MPLBACKEND": "Agg"}


def run(code: str, lang: str, workspace: Path, cfg: dict) -> tuple[int, str, str]:
    """Run code ('python' or 'shell') sandboxed. Returns (exit_code, output, backend)."""
    workspace.mkdir(parents=True, exist_ok=True)
    timeout = int(cfg.get("exec_timeout", 60))
    backend = pick_backend(cfg)
    if backend == "none" and not cfg.get("allow_unsandboxed"):
        return 126, ("Refused: no sandbox available (install/start Docker, or on Linux install bubblewrap). "
                     "Set allow_unsandboxed: true only if you accept running model-written code unprotected."), backend

    if backend == "docker":
        image = cfg.get("sandbox_image", "argus-sandbox:latest")
        inner = ["python", "-I", "-"] if lang == "python" else ["sh", "-s"]
        container = f"argus-sbx-{uuid.uuid4().hex[:12]}"
        cmd = [*docker_base(cfg), "run", "--rm", "-i", "--name", container, "--network", "none", "--read-only", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges", "--pids-limit", "128", "--memory", cfg.get("sandbox_memory", "1g"),
               "--cpus", str(cfg.get("sandbox_cpus", 1)), "--user", str(cfg.get("sandbox_user") or _docker_user()), "--tmpfs", "/tmp:rw,size=256m",
               "-e", "HOME=/work", "-e", "MPLCONFIGDIR=/tmp", "-v", f"{workspace.resolve()}:/work:rw", "-w", "/work",
               *_skills_mounts(workspace), image, *inner]
        stdin, env, limited = code, None, False
    else:
        container = None
        inner = [*runtime.python_cmd(), "-I", "-"] if lang == "python" else ["/bin/sh", "-s"]
        stdin, env, limited = code, _clean_env(workspace), True
        if backend == "seatbelt":
            cmd = ["sandbox-exec", "-p", seatbelt_profile(workspace), *inner]
        elif backend == "bwrap":
            ws = str(workspace.resolve())
            binds = []
            for d in ("/usr", "/bin", "/lib", "/lib64", "/etc/alternatives", "/etc/ssl", sys.base_prefix, sys.prefix):
                if Path(d).exists():
                    binds += ["--ro-bind", d, d]
            skills = _skills_dir(workspace)
            ro = ["--ro-bind", str(skills), str(skills)] if skills else []  # after the workspace bind, so it wins
            cmd = ["bwrap", *binds, "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--bind", ws, ws, *ro,
                   "--chdir", ws, "--unshare-all", "--die-with-parent", "--new-session", *inner]
        else:  # explicitly allowed unsandboxed
            cmd = inner

    if limited:
        cmd = _with_limits(cmd, timeout)
    proc = subprocess.Popen(cmd, cwd=workspace, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=env, **(runtime.detach() if limited else {}))
    try:
        out, err = proc.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        if container:  # killing the docker client does not stop the container itself
            subprocess.run([*docker_base(cfg), "rm", "-f", container], capture_output=True, timeout=30)
        runtime.kill_tree(proc)
        proc.communicate()
        return 124, f"Timed out after {timeout}s.", backend
    return proc.returncode, (out or "") + (f"\n[stderr]\n{err}" if err else ""), backend
