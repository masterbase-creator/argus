"""Keeps the desktop app up to date from Argus's GitHub releases.

How it works:
1. Check. A few minutes after the app starts and every 12 hours after that, Argus asks GitHub for the latest release
   and compares its version with this one. Only the version number goes out; nothing about you.
2. Download and verify. It downloads the file for this computer (Mac Apple Silicon / Intel .dmg, Windows Setup.exe,
   Linux AppImage) and installs it only if its SHA-256 matches SHA256SUMS.txt from the same release. A damaged or
   partial download is never installed. (The release isn't signed with a separate key: whoever controls the GitHub
   repository controls the updates. That is why "Install automatically" is something you switch on.)
3. Install. Argus quits, a small helper swaps in the new version (macOS: replaces Argus.app; Windows: runs the
   installer silently; Linux: replaces the AppImage), restarts the 24/7 team service if you use it, and opens Argus
   again. Your data lives in your Argus folder, apart from the app, so an update never touches it.

Modes (Settings > General > Updates): "ask" (default: a banner tells you, you press Update), "auto" (downloads in the
background and installs when you quit Argus), "off". People running Argus from source get a notice to `git pull`.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from . import __version__

REPO = "masterbase-creator/argus"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES = f"https://github.com/{REPO}/releases"
SUMS = "SHA256SUMS.txt"
EVERY = 12 * 3600
FIRST_CHECK_DELAY = 120
MAX_DOWNLOAD = 1_500_000_000
STATE_KEY = "update_state"
MODES = ("ask", "auto", "off")
_LOCK = threading.Lock()
_JOB: dict = {"phase": "idle", "done": 0, "total": 0, "error": ""}  # this process's download / install progress


# --------------------------------------------------------------------------- versions and this install

def parse_version(v: str) -> tuple:
    """'v0.10.2' -> (0, 10, 2, 1); pre-releases ('0.5.0rc1', '0.5.0-beta.2') sort before the release."""
    m = re.match(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(.*)$", (v or "").strip())
    if not m:
        return (0, 0, 0, 0)
    nums = tuple(int(x or 0) for x in m.groups()[:3])
    return nums + ((0,) if m.group(4).strip(".-+ ") else (1,))


def newer(latest: str, current: str = __version__) -> bool:
    return parse_version(latest) > parse_version(current)


def asset_name() -> str | None:
    """The release file for this computer, or None if there is no download for it."""
    machine = platform.machine().lower()
    if sys.platform == "darwin":
        return "Argus-macOS-AppleSilicon.dmg" if machine in ("arm64", "aarch64") else "Argus-macOS-Intel.dmg"
    if sys.platform == "win32":
        return "Argus-Windows-Setup.exe"
    if sys.platform.startswith("linux") and machine in ("x86_64", "amd64"):
        return "Argus-Linux-x86_64.AppImage"
    return None


def mac_app() -> Path | None:
    """The Argus.app this process runs from (…/Argus.app/Contents/MacOS/Argus)."""
    exe = Path(sys.executable).resolve()
    for p in exe.parents:
        if p.suffix == ".app":
            return p
    return None


def install_kind() -> str:
    """mac | windows | appimage | source (a git checkout or pip install: update with git pull / pip)."""
    if getattr(sys, "frozen", False):
        if sys.platform == "darwin" and mac_app():
            return "mac"
        if sys.platform == "win32":
            return "windows"
    if sys.platform.startswith("linux") and os.environ.get("APPIMAGE"):
        return "appimage"
    return "source"


def cannot_install() -> str:
    """Why this copy can't update itself ('' if it can)."""
    kind = install_kind()
    if kind == "source":
        return "You run Argus from source: update with git pull (then pip install -e . if dependencies changed)."
    if not asset_name():
        return "There's no download for this kind of computer."
    if kind == "mac":
        app = mac_app()
        if "AppTranslocation" in str(app) or str(app).startswith("/Volumes/"):
            return "Move Argus to your Applications folder first (it's running from the download or a disk image)."
        if not os.access(app.parent, os.W_OK):
            return f"Argus can't write to {app.parent}. Install the new version by hand, or move Argus somewhere you can write."
    if kind == "appimage" and not os.access(Path(os.environ["APPIMAGE"]).parent, os.W_OK):
        return "Argus can't replace its AppImage in that folder. Download the new version by hand."
    return ""


# --------------------------------------------------------------------------- settings and saved state

def _store():
    from . import skills

    return skills.store()


def state() -> dict:
    try:
        return dict(_store().get(STATE_KEY, {}) or {})
    except Exception:  # noqa: BLE001 - no store yet
        return {}


def _save(**changes) -> dict:
    return _store().update(STATE_KEY, lambda s: (s.update(changes), dict(s))[1], {})


def mode() -> str:
    m = state().get("mode") or "ask"
    return m if m in MODES else "ask"


def set_mode(m: str) -> dict:
    if m not in MODES:
        raise ValueError("Updates: choose ask, auto or off.")
    _save(mode=m)
    return status()


def skip(version: str) -> dict:
    _save(skipped=version)
    return status()


def status() -> dict:
    s = state()
    latest = s.get("latest") or ""
    avail = bool(latest) and newer(latest)
    ready = s.get("ready") or {}
    return {"current": __version__, "latest": latest, "available": avail, "notes": s.get("notes", ""),
            "url": s.get("url") or RELEASES, "published": s.get("published", ""), "checked": s.get("checked", 0),
            "check_error": s.get("check_error", ""), "mode": mode(), "kind": install_kind(),
            "cannot": cannot_install(), "skipped": s.get("skipped") == latest and avail,
            "ready": avail and ready.get("version") == latest and Path(ready.get("path", "")).exists(),
            "just_updated": s.get("installing") == __version__ and s.get("installed_from", __version__) != __version__,
            "job": dict(_JOB)}


def seen_update() -> dict:
    """The 'Updated to x' note was shown: forget it."""
    _save(installing="", installed_from="")
    return status()


# --------------------------------------------------------------------------- talking to GitHub

def _get(url: str, timeout: float = 20):
    req = urllib.request.Request(url, headers={"User-Agent": f"Argus-updater/{__version__}",
                                               "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 - fixed https URLs on github.com


def check(force: bool = False) -> dict:
    """Ask GitHub for the latest release (at most every 12 hours unless forced). Never raises."""
    s = state()
    if not force and time.time() - (s.get("checked") or 0) < EVERY:
        return status()
    try:
        with _get(API) as r:
            rel = json.loads(r.read(2_000_000))
        if rel.get("draft") or rel.get("prerelease"):
            raise ValueError("the latest release is a draft or pre-release")
        assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])
                  if str(a.get("browser_download_url", "")).startswith(f"https://github.com/{REPO}/releases/download/")}
        _save(checked=int(time.time()), latest=str(rel.get("tag_name") or "").lstrip("v"),
              notes=str(rel.get("body") or "")[:6000], url=rel.get("html_url") or RELEASES,
              published=rel.get("published_at") or "", assets=assets, check_error="")
    except Exception as e:  # noqa: BLE001 - offline, rate-limited, GitHub down: try again later
        _save(checked=int(time.time()), check_error=f"{type(e).__name__}: {e}"[:300])
    return status()


def _updates_dir() -> Path:
    d = Path(_store().data_dir) / "updates"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _expected_sha(assets: dict, name: str) -> str:
    if SUMS not in assets:
        raise ValueError("this release has no checksum file, so Argus won't install it automatically")
    with _get(assets[SUMS]) as r:
        text = r.read(200_000).decode("utf-8", "replace")
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].lstrip("*") == name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    raise ValueError(f"{name} isn't listed in {SUMS}")


def download() -> Path:
    """Download and verify the latest release for this computer. Returns the verified file."""
    s = state()
    latest, assets, name = s.get("latest") or "", s.get("assets") or {}, asset_name()
    if not latest or not newer(latest):
        raise ValueError("Argus is up to date.")
    why = cannot_install()
    if why:
        raise ValueError(why)
    if name not in assets:
        raise ValueError(f"Release {latest} has no {name} yet. Try again later.")
    ready = s.get("ready") or {}
    if ready.get("version") == latest and Path(ready.get("path", "")).exists():
        return Path(ready["path"])
    want = _expected_sha(assets, name)
    out_dir = _updates_dir()
    for old in out_dir.iterdir():  # one update at a time: drop older downloads
        shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)
    part = out_dir / (name + ".part")
    h = hashlib.sha256()
    _JOB.update(phase="downloading", done=0, total=0, error="")
    with _get(assets[name], timeout=60) as r, open(part, "wb") as f:
        _JOB["total"] = int(r.headers.get("Content-Length") or 0)
        while chunk := r.read(1 << 20):
            f.write(chunk)
            h.update(chunk)
            _JOB["done"] += len(chunk)
            if _JOB["done"] > MAX_DOWNLOAD:
                raise ValueError("the download is far bigger than expected")
    if h.hexdigest() != want:
        part.unlink(missing_ok=True)
        raise ValueError("the download doesn't match the release's checksum, so it wasn't installed")
    final = out_dir / name
    os.replace(part, final)
    _save(ready={"version": latest, "path": str(final), "sha256": want})
    return final


# --------------------------------------------------------------------------- installing

def _helper_mac(new_app: Path, app: Path, relaunch: bool) -> list[str]:
    from . import team

    plist = team.plist_path()
    script = f"""#!/bin/sh
pid={os.getpid()}
while kill -0 "$pid" 2>/dev/null; do sleep 0.3; done
app={_q(app)}; new={_q(new_app)}; old="$app.old-$$"
if mv "$app" "$old"; then
  if mv "$new" "$app"; then rm -rf "$old"; else mv "$old" "$app"; fi
fi
xattr -dr com.apple.quarantine "$app" 2>/dev/null
[ -f {_q(plist)} ] && launchctl kickstart -k "gui/$(id -u)/{team.LABEL}" 2>/dev/null
{'open "$app"' if relaunch else ':'}
rm -f "$0"
"""
    return _write_helper(script, ".sh")


def _helper_linux(new_file: Path, target: Path, relaunch: bool) -> list[str]:
    script = f"""#!/bin/sh
pid={os.getpid()}
while kill -0 "$pid" 2>/dev/null; do sleep 0.3; done
chmod 755 {_q(new_file)} && mv -f {_q(new_file)} {_q(target)}
systemctl --user try-restart argus-team.service 2>/dev/null
{f'nohup {_q(target)} >/dev/null 2>&1 &' if relaunch else ':'}
rm -f "$0"
"""
    return _write_helper(script, ".sh")


def _helper_windows(setup: Path, relaunch: bool) -> list[str]:
    exe = Path(sys.executable)
    script = f"""@echo off
:wait
tasklist /FI "PID eq {os.getpid()}" /NH 2>nul | find " {os.getpid()} " >nul && (timeout /t 1 /nobreak >nul & goto wait)
"{setup}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS
{f'start "" "{exe}"' if relaunch else ''}
del "%~f0"
"""
    return _write_helper(script, ".cmd")


def _q(p) -> str:
    return "'" + str(p).replace("'", "'\\''") + "'"


def _write_helper(text: str, suffix: str) -> list[str]:
    fd, path = tempfile.mkstemp(prefix="argus-update-", suffix=suffix, dir=_updates_dir())
    with os.fdopen(fd, "w", encoding="utf-8", newline="\r\n" if suffix == ".cmd" else "\n") as f:
        f.write(text)
    os.chmod(path, 0o700)
    return ["cmd", "/c", path] if suffix == ".cmd" else ["/bin/sh", path]


def _prepare_mac(dmg: Path, app: Path) -> Path:
    """Copy Argus.app out of the disk image to a hidden folder next to the installed app (same disk: an atomic move)."""
    mount = Path(tempfile.mkdtemp(prefix="argus-dmg-"))
    staged = app.parent / ".Argus-update.app"
    shutil.rmtree(staged, ignore_errors=True)
    subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", str(mount), str(dmg)],
                   check=True, capture_output=True, timeout=120)
    try:
        src = next((p for p in mount.iterdir() if p.suffix == ".app"), None)
        if not src:
            raise ValueError("the disk image has no app in it")
        subprocess.run(["ditto", str(src), str(staged)], check=True, capture_output=True, timeout=300)
    finally:
        subprocess.run(["hdiutil", "detach", str(mount), "-force"], capture_output=True, timeout=60)
        shutil.rmtree(mount, ignore_errors=True)
    return staged


def install(relaunch: bool = True) -> list[str]:
    """Start the helper that installs the downloaded update once this process exits. The caller must then quit.
    Returns the helper's command (for the log)."""
    s = state()
    ready = s.get("ready") or {}
    path = Path(ready.get("path", ""))
    if not (ready.get("version") and path.exists() and newer(ready["version"])):
        raise ValueError("No verified update is downloaded yet.")
    if _sha_file(path) != ready.get("sha256"):  # changed on disk since it was verified
        path.unlink(missing_ok=True)
        _save(ready={})
        raise ValueError("The downloaded update changed on disk, so it was deleted. Download it again.")
    kind = install_kind()
    _JOB.update(phase="installing", error="")
    if kind == "mac":
        app = mac_app()
        cmd = _helper_mac(_prepare_mac(path, app), app, relaunch)
    elif kind == "windows":
        cmd = _helper_windows(path, relaunch)
    elif kind == "appimage":
        target = Path(os.environ["APPIMAGE"])
        new = target.parent / f".{target.name}.new"
        shutil.copyfile(path, new)
        cmd = _helper_linux(new, target, relaunch)
    else:
        raise ValueError(cannot_install() or "This copy of Argus can't update itself.")
    from . import runtime

    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, **runtime.detach())
    _save(ready={}, installed_from=__version__, installing=ready["version"])
    return cmd


def update_now() -> None:
    """Download, verify, install and restart (runs on a background thread; progress in status()['job'])."""
    if not _LOCK.acquire(blocking=False):
        return
    try:
        download()
        install(relaunch=True)
        _JOB["phase"] = "restarting"
        time.sleep(1.0)  # let the web page see "restarting"
        os._exit(0)
    except Exception as e:  # noqa: BLE001
        _JOB.update(phase="error", error=str(e)[:400])
    finally:
        _LOCK.release()


def install_on_quit() -> None:
    """Called as the desktop app quits: in "auto" mode, install a verified download now (Argus doesn't reopen)."""
    try:
        if mode() == "auto" and status()["ready"] and not cannot_install():
            install(relaunch=False)
    except Exception:  # noqa: BLE001 - never block quitting
        pass


def background() -> None:
    """The desktop app's update loop: check now and then; in "auto" mode, download in the background."""
    def loop():
        time.sleep(FIRST_CHECK_DELAY)
        while True:
            try:
                if mode() != "off":
                    st = check()
                    if st["available"] and mode() == "auto" and not st["cannot"] and not st["ready"]:
                        with _LOCK:
                            download()
                        _JOB.update(phase="idle")
            except Exception as e:  # noqa: BLE001
                _JOB.update(phase="error", error=str(e)[:400])
            time.sleep(3600)

    threading.Thread(target=loop, name="argus-updates", daemon=True).start()
