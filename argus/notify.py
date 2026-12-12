"""Desktop notifications that look like Argus: its name and its owl icon, on every system.

- macOS: native notifications posted by Argus.app itself (UNUserNotificationCenter), so macOS shows Argus's icon and
  lists Argus under System Settings > Notifications. From a pip install, a copy of Argus.app in Applications posts it
  for us; without one, AppleScript is the last resort (macOS then shows its Script Editor icon).
- Windows: a toast under the Argus app id the installer gives its Start menu shortcut (Argus's name and icon).
- Linux: notify-send with the Argus icon and app name.

Text is always passed as data (arguments or environment), never spliced into a script.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

APP_NAME = "Argus"
BUNDLE_ID = "dev.argus.desktop"
WIN_APP_ID = "Argus.Desktop"  # packaging/windows.iss gives the Start menu shortcut this AppUserModelID
NOTIFY_FLAG = "--argus-notify"
ICON = Path(__file__).parent / "webapp" / "static" / "icon.png"
_QUIET = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}


def send(message: str, title: str = APP_NAME) -> bool:
    """Show a notification. True if one was handed to the system."""
    message, title = str(message)[:240], str(title)[:80] or APP_NAME
    try:
        if sys.platform == "darwin":
            return _mac(title, message)
        if sys.platform == "win32":
            return _windows(title, message)
        return _linux(title, message)
    except Exception:
        return False


# --------------------------------------------------------------------------- macOS

def _in_app_bundle() -> bool:
    try:
        from Foundation import NSBundle

        return NSBundle.mainBundle().bundleIdentifier() == BUNDLE_ID
    except Exception:
        return False


def _installed_app() -> Path | None:
    for base in (Path("/Applications"), Path.home() / "Applications"):
        exe = base / "Argus.app" / "Contents" / "MacOS" / "Argus"
        if exe.exists():
            return exe
    return None


def _mac(title: str, message: str) -> bool:
    if _in_app_bundle():
        return post_native(title, message)
    exe = _installed_app()
    if exe:  # the app posts it, so it carries Argus's icon
        subprocess.Popen([str(exe), NOTIFY_FLAG, title, message], **_QUIET, start_new_session=True)
        return True
    subprocess.Popen(["osascript", "-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                      "-e", "end run", title, message], **_QUIET)
    return True


def post_native(title: str, message: str, wait: float = 0.0) -> bool:
    """Post from inside Argus.app. The first time, macOS asks you once whether Argus may send notifications."""
    import UserNotifications as UN

    center = UN.UNUserNotificationCenter.currentNotificationCenter()
    done = threading.Event()

    def authorized(granted, error):
        if granted:
            content = UN.UNMutableNotificationContent.alloc().init()
            content.setTitle_(title)
            content.setBody_(message)
            content.setSound_(UN.UNNotificationSound.defaultSound())
            req = UN.UNNotificationRequest.requestWithIdentifier_content_trigger_(os.urandom(8).hex(), content, None)
            center.addNotificationRequest_withCompletionHandler_(req, lambda err: done.set())
        else:
            done.set()

    center.requestAuthorizationWithOptions_completionHandler_(
        UN.UNAuthorizationOptionAlert | UN.UNAuthorizationOptionSound, authorized)
    if wait:
        done.wait(wait)
    return True


# --------------------------------------------------------------------------- Windows

_PS = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml('<toast><visual><binding template="ToastGeneric"><text></text><text></text></binding></visual></toast>')
$t = $x.GetElementsByTagName('text')
$t.Item(0).InnerText = $env:ARGUS_N_TITLE
$t.Item(1).InnerText = $env:ARGUS_N_BODY
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:ARGUS_N_APP).Show(
  [Windows.UI.Notifications.ToastNotification]::new($x))
"""


def _windows_installed() -> bool:
    start = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    common = Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return any((d / "Argus.lnk").exists() or (d / "Argus" / "Argus.lnk").exists() for d in (start, common))


def _windows(title: str, message: str) -> bool:
    if not _windows_installed():  # without the installer's shortcut Windows would show PowerShell's name and icon
        return False
    env = {**os.environ, "ARGUS_N_TITLE": title, "ARGUS_N_BODY": message, "ARGUS_N_APP": WIN_APP_ID}
    subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _PS],
                     env=env, **_QUIET, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return True


# --------------------------------------------------------------------------- Linux

def _linux(title: str, message: str) -> bool:
    if not shutil.which("notify-send"):
        return False
    subprocess.Popen(["notify-send", "-a", APP_NAME, "-i", str(ICON), "--", title, message], **_QUIET)
    return True
