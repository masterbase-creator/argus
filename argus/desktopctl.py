"""Desktop app control: Argus operates native apps the way BIP operates the browser.

Read an app's window as a numbered list of its controls (buttons, fields, menus, text), then click, type, press keys
or pick menu items, and take a screenshot of a window.

* **macOS:** the Accessibility API through System Events (JavaScript for Automation). macOS asks you once to allow
  Accessibility (and Screen Recording for screenshots) for the app Argus runs in.
* **Windows:** UI Automation through PowerShell (no extra install).
* **Linux:** listing windows, focusing, typing and keys through `wmctrl` and `xdotool` if installed; reading
  controls is not supported yet.

Safety, on top of the normal policy:
* **Off by default.** Turn it on in Autopilot → Apps (or `desktop_apps.enabled: true`).
* **Blocked apps** can never be operated: terminals, system settings, password managers, keychains, script editors,
  Argus and Claude themselves; add your own. An optional allow-list limits control to the apps you name.
* Every action (click, type, key, menu, open) **asks you first** unless you change the policy for the `desktop` risk
  class, and even then Argus asks before anything that sends, buys, pays, deletes, submits, signs or publishes.
* It never types into password fields, never types secrets, and team agents never operate apps unattended.
* What it reads from a window is untrusted (it can contain text from anywhere), like a web page.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import security, skills
from .skills import skill

ALWAYS_BLOCKED = {
    # terminals and shells
    "terminal", "iterm", "iterm2", "warp", "alacritty", "kitty", "hyper", "wezterm", "ghostty", "cmd", "powershell",
    "pwsh", "windowsterminal", "windows terminal", "conhost", "gnome-terminal", "konsole", "xterm", "tilix",
    # system settings, security and credentials
    "system settings", "system preferences", "keychain access", "passwords", "1password", "1password 7", "bitwarden",
    "lastpass", "dashlane", "keepassxc", "enpass", "proton pass", "securityagent", "systemsettings", "regedit",
    "registry editor", "taskmgr", "task manager", "mmc", "control panel", "gnome-control-center", "seahorse",
    # automation that could run anything
    "script editor", "automator", "shortcuts", "activity monitor",
    # ourselves
    "argus", "claude", "python", "python3",
}
CONSEQUENTIAL = re.compile(
    r"\b(send|submit|buy|purchase|pay|order|checkout|confirm|delete|remove|erase|empty|trash|transfer|sign|publish|"
    r"post|share|tweet|reply all|approve|accept|install|uninstall|format|overwrite|replace all|unsubscribe|"
    r"log ?out|sign ?out|quit|shut ?down|restart)\b", re.I)
KEYS = {"return": 36, "enter": 76, "tab": 48, "space": 49, "delete": 51, "escape": 53, "esc": 53, "left": 123,
        "right": 124, "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
        "forwarddelete": 117, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96}
MODS = {"cmd": "command down", "command": "command down", "ctrl": "control down", "control": "control down",
        "alt": "option down", "option": "option down", "shift": "shift down"}
DANGEROUS_COMBOS = {"cmd+q", "cmd+w", "cmd+delete", "cmd+backspace", "ctrl+alt+delete", "alt+f4", "cmd+shift+delete",
                    "ctrl+w", "ctrl+q", "cmd+option+esc", "cmd+alt+esc"}
MAX_ELEMENTS = 250
_TREES: dict[str, dict] = {}  # app (lowercase) -> {"at": t, "items": {id: element}}


class DesktopError(RuntimeError):
    pass


# --------------------------------------------------------------------------- settings and rules

def settings() -> dict:
    cfg = skills._cfg().get("desktop_apps") or {}
    saved = skills.store().get("desktop_settings", {}) or {}
    s = {"enabled": False, "allowed": [], "blocked": [], **{k: v for k, v in cfg.items()
                                                              if k in ("enabled", "allowed", "blocked")}, **saved}
    s["allowed"] = [str(a).strip() for a in s.get("allowed") or [] if str(a).strip()]
    s["blocked"] = [str(a).strip() for a in s.get("blocked") or [] if str(a).strip()]
    return s


def save_settings(patch: dict) -> dict:
    cur = skills.store().get("desktop_settings", {}) or {}
    if "enabled" in patch:
        cur["enabled"] = bool(patch["enabled"])
    for k in ("allowed", "blocked"):
        if k in patch:
            v = patch[k]
            items = v if isinstance(v, list) else re.split(r"[,\n]", str(v or ""))
            cur[k] = [str(x).strip()[:80] for x in items if str(x).strip()][:100]
    skills.store().put("desktop_settings", cur)
    return settings()


def _key(app: str) -> str:
    name = re.sub(r"\.(app|exe)$", "", (app or "").strip().lower())
    return name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]


def blocked(app: str) -> str | None:
    """Why this app may not be operated, or None."""
    k = _key(app)
    if not k:
        return "no app given"
    st = settings()
    if k in ALWAYS_BLOCKED or any(k.startswith(b + " ") for b in ALWAYS_BLOCKED if len(b) > 4):
        return f"{app} is always blocked (terminals, settings, password managers and Argus itself can't be operated)"
    if k in {_key(b) for b in st["blocked"]}:
        return f"{app} is on your blocked list"
    if st["allowed"] and k not in {_key(a) for a in st["allowed"]}:
        return f"{app} isn't on your list of apps Argus may operate (Autopilot → Apps)"
    return None


def review(tool: str, args_json: str, tainted: bool) -> tuple[str, str] | None:
    """Extra rules for desktop actions: ("deny"|"ask", why) or None. Called by security.decide; never touches an app."""
    try:
        args = json.loads(args_json or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(args, dict):
        return None
    if not settings()["enabled"]:
        return "deny", "desktop app control is off (turn it on in Autopilot → Apps)"
    app = str(args.get("app") or "")
    why = blocked(app)
    if why:
        return "deny", why
    if tool == "desktop_key" and _combo(str(args.get("keys") or "")) in DANGEROUS_COMBOS:
        return "ask", f"press {args.get('keys')} in {app} (it can close or delete things)"
    label = ""
    if tool == "desktop_click":
        el = _TREES.get(_key(app), {}).get("items", {}).get(str(args.get("element") or ""))
        label = " ".join(str(el.get(k) or "") for k in ("name", "description")) if el else str(args.get("element") or "")
    elif tool == "desktop_menu":
        label = str(args.get("path") or "")
    if label and CONSEQUENTIAL.search(label):
        return "ask", f"press \"{label.strip()[:60]}\" in {app}"
    if tool == "desktop_type" and tainted:
        return "ask", f"type into {app} after reading outside content"
    return None


def _combo(keys: str) -> str:
    parts = [p.strip().lower() for p in re.split(r"[+\s]+", keys) if p.strip()]
    mods = sorted(p for p in parts if p in MODS or p in ("win", "super"))
    rest = [p for p in parts if p not in mods]
    norm = {"command": "cmd", "control": "ctrl", "option": "alt"}
    return "+".join([norm.get(m, m) for m in mods] + rest)


def _need(app: str) -> None:
    if not settings()["enabled"]:
        raise DesktopError("desktop app control is off. Turn it on in Autopilot → Apps.")
    why = blocked(app)
    if why:
        raise DesktopError(why)


# --------------------------------------------------------------------------- backends

def _run(cmd: list[str], *, input_text: str | None = None, timeout: int = 40, env: dict | None = None) -> str:
    try:
        p = subprocess.run(cmd, input=input_text, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, **(env or {})})
    except subprocess.TimeoutExpired:
        raise DesktopError("the app didn't answer in time")
    except FileNotFoundError:
        raise DesktopError(f"{cmd[0]} isn't available on this computer")
    if p.returncode != 0:
        err = (p.stderr or p.stdout).strip()
        if "-1719" in err or "-25211" in err or "assistive access" in err.lower() or "not allowed" in err.lower():
            raise DesktopError("macOS hasn't allowed Accessibility for Argus yet: System Settings → Privacy & Security "
                               "→ Accessibility, then turn on the app Argus runs in (Argus, Terminal or Python)")
        raise DesktopError(security.redact(err)[:300] or f"failed ({p.returncode})")
    return p.stdout


JXA = r"""
function run(argv) {
  const a = JSON.parse(argv[0]);
  const se = Application("System Events");
  const out = (o) => JSON.stringify(o);
  if (a.op === "list") {
    return out(se.processes.whose({backgroundOnly: false})().map(p => ({name: p.name(), front: p.frontmost()})));
  }
  const p = se.processes.byName(a.app);
  if (!p.exists()) return out({error: a.app + " isn't running"});
  const win = () => { const w = p.windows(); if (!w.length) throw new Error("no open window"); return w[a.window || 0]; };
  const attr = (e, f) => { try { const v = e[f](); return v === null || v === undefined ? "" : v; } catch (x) { return ""; } };
  const resolve = (path) => {
    let e = win();
    if (!path) return e;
    for (const i of String(path).split(".").slice(1)) e = e.uiElements()[parseInt(i)];
    return e;
  };
  if (a.op === "read") {
    const w = win(), items = [];
    const walk = (e, id, depth) => {
      if (items.length >= a.max || depth > a.depth) return;
      const role = attr(e, "role");
      let val = attr(e, "value");
      if (typeof val !== "string" && typeof val !== "number") val = "";
      items.push({id: id, role: role, subrole: attr(e, "subrole"), name: String(attr(e, "name")).slice(0, 120),
                  description: String(attr(e, "description")).slice(0, 120),
                  value: role === "AXSecureTextField" ? "" : String(val).slice(0, 200),
                  enabled: attr(e, "enabled") !== false, focused: attr(e, "focused") === true, depth: depth});
      let kids = [];
      try { kids = e.uiElements(); } catch (x) {}
      for (let i = 0; i < kids.length; i++) walk(kids[i], id + "." + i, depth + 1);
    };
    walk(w, "0", 0);
    return out({title: attr(w, "name"), items: items});
  }
  if (a.op === "click") {
    const e = resolve(a.element);
    try { e.actions.byName("AXPress").perform(); } catch (x) { e.click(); }
    return out({ok: true});
  }
  if (a.op === "type") {
    Application(a.app).activate(); delay(0.3);
    if (a.element) {
      const e = resolve(a.element);
      if (attr(e, "role") === "AXSecureTextField" || attr(e, "subrole") === "AXSecureTextField")
        return out({error: "refused: that's a password field"});
      try { e.focused = true; } catch (x) {}
      if (a.replace) { try { e.value = a.text; return out({ok: true}); } catch (x) {} }
    }
    se.keystroke(a.text);
    return out({ok: true});
  }
  if (a.op === "key") {
    Application(a.app).activate(); delay(0.3);
    if (a.code !== null) se.keyCode(a.code, {using: a.mods}); else se.keystroke(a.char, {using: a.mods});
    return out({ok: true});
  }
  if (a.op === "menu") {
    const parts = a.path;
    let m = p.menuBars[0].menuBarItems.byName(parts[0]).menus[0];
    for (let i = 1; i < parts.length - 1; i++) m = m.menuItems.byName(parts[i]).menus[0];
    m.menuItems.byName(parts[parts.length - 1]).click();
    return out({ok: true});
  }
  if (a.op === "focus") { Application(a.app).activate(); return out({ok: true}); }
  return out({error: "unknown op"});
}
"""

PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms
$a = $env:ARGUS_DESKTOP_ARGS | ConvertFrom-Json
function Out($o) { $o | ConvertTo-Json -Depth 6 -Compress }
$AE = [System.Windows.Automation.AutomationElement]
if ($a.op -eq 'list') {
  Out @(Get-Process | Where-Object { $_.MainWindowTitle } | ForEach-Object { @{ name = $_.ProcessName; title = $_.MainWindowTitle } }); exit
}
$proc = Get-Process -Name $a.app -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
if (-not $proc) { Out @{ error = "$($a.app) isn't running" }; exit }
$win = $AE::FromHandle($proc.MainWindowHandle)
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
function Resolve($path) {
  $e = $win
  if ($path) { foreach ($i in ($path -split '\.' | Select-Object -Skip 1)) {
    $c = $walker.GetFirstChild($e); for ($k = 0; $k -lt [int]$i; $k++) { $c = $walker.GetNextSibling($c) }; $e = $c } }
  return $e
}
if ($a.op -eq 'read') {
  $items = New-Object System.Collections.ArrayList
  function Walk($e, $id, $d) {
    if ($items.Count -ge $a.max -or $d -gt $a.depth -or -not $e) { return }
    $c = $e.Current; $val = ''
    try { if (-not $c.IsPassword) { $val = $e.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value } } catch {}
    [void]$items.Add(@{ id = $id; role = $c.ControlType.ProgrammaticName -replace 'ControlType\.', ''; name = "$($c.Name)";
      description = "$($c.HelpText)"; value = "$val"; enabled = $c.IsEnabled; focused = $c.HasKeyboardFocus;
      subrole = $(if ($c.IsPassword) { 'password' } else { '' }); depth = $d })
    $ch = $walker.GetFirstChild($e); $i = 0
    while ($ch) { Walk $ch "$id.$i" ($d + 1); $ch = $walker.GetNextSibling($ch); $i++ }
  }
  Walk $win '0' 0
  Out @{ title = $win.Current.Name; items = $items }; exit
}
if ($a.op -eq 'focus' -or $a.op -eq 'type' -or $a.op -eq 'key') { (New-Object -ComObject WScript.Shell).AppActivate($proc.Id) | Out-Null; Start-Sleep -Milliseconds 300 }
if ($a.op -eq 'click') {
  $e = Resolve $a.element
  try { $e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke() }
  catch { $e.SetFocus(); [System.Windows.Forms.SendKeys]::SendWait(' ') }
  Out @{ ok = $true }; exit
}
if ($a.op -eq 'type') {
  if ($a.element) {
    $e = Resolve $a.element
    if ($e.Current.IsPassword) { Out @{ error = "refused: that's a password field" }; exit }
    $e.SetFocus()
    if ($a.replace) { try { $e.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($a.text); Out @{ ok = $true }; exit } catch {} }
  }
  [System.Windows.Forms.SendKeys]::SendWait(($a.text -replace '([+^%~(){}\[\]])', '{$1}')); Out @{ ok = $true }; exit
}
if ($a.op -eq 'key') { [System.Windows.Forms.SendKeys]::SendWait($a.sendkeys); Out @{ ok = $true }; exit }
if ($a.op -eq 'menu') { Out @{ error = 'menus: use desktop_read and desktop_click on the menu items in Windows' }; exit }
if ($a.op -eq 'focus') { Out @{ ok = $true }; exit }
Out @{ error = 'unknown op' }
"""

WIN_KEYS = {"return": "{ENTER}", "enter": "{ENTER}", "tab": "{TAB}", "escape": "{ESC}", "esc": "{ESC}",
            "delete": "{BACKSPACE}", "forwarddelete": "{DELETE}", "up": "{UP}", "down": "{DOWN}", "left": "{LEFT}",
            "right": "{RIGHT}", "home": "{HOME}", "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}",
            "space": " ", "f1": "{F1}", "f2": "{F2}", "f3": "{F3}", "f4": "{F4}", "f5": "{F5}"}


class Backend:
    name = "none"

    def call(self, op: str, **args) -> dict:
        raise DesktopError(f"desktop app control isn't supported on {sys.platform} yet")


class MacBackend(Backend):
    name = "macos"

    def call(self, op: str, **args) -> dict:
        if op == "list":
            try:  # NSWorkspace needs no permission
                from AppKit import NSWorkspace

                apps = NSWorkspace.sharedWorkspace().runningApplications()
                return {"apps": [{"name": str(a.localizedName()), "front": bool(a.isActive())}
                                 for a in apps if a.activationPolicy() == 0 and a.localizedName()]}
            except Exception:
                pass
        if op == "open":
            _run(["open", "-a", args["app"]])
            return {"ok": True}
        if op == "key":
            combo = _combo(args["keys"]).split("+")
            key = combo[-1]
            args = {**args, "mods": [MODS[m] for m in combo[:-1] if m in MODS], "code": KEYS.get(key),
                    "char": key if key not in KEYS else ""}
            if args["code"] is None and len(key) != 1:
                raise DesktopError(f"unknown key {key}")
        raw = _run(["osascript", "-l", "JavaScript", "-e", JXA, json.dumps({"op": op, **args})])
        out = json.loads(raw.strip() or "{}")
        if isinstance(out, list):
            return {"apps": out}
        if out.get("error"):
            raise DesktopError(out["error"])
        return out

    def screenshot(self, app: str, path: Path) -> Path:
        wid = None
        try:
            import Quartz

            for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID):
                if str(w.get("kCGWindowOwnerName", "")).lower() == app.lower() and w.get("kCGWindowLayer", 1) == 0:
                    wid = w.get("kCGWindowNumber")
                    break
        except Exception:
            pass
        if wid is None:
            raise DesktopError(f"no visible window of {app}")
        _run(["screencapture", "-x", "-o", f"-l{wid}", str(path)])
        if not path.exists() or path.stat().st_size < 1000:
            raise DesktopError("macOS hasn't allowed Screen Recording for Argus yet: System Settings → Privacy & Security → Screen Recording")
        return path


class WinBackend(Backend):
    name = "windows"

    def call(self, op: str, **args) -> dict:
        if op == "open":
            _run(["powershell", "-NoProfile", "-Command", "Start-Process -FilePath $env:ARGUS_APP"], env={"ARGUS_APP": args["app"]})
            return {"ok": True}
        if op == "key":
            combo = _combo(args["keys"]).split("+")
            pre = "".join({"ctrl": "^", "alt": "%", "shift": "+"}.get(m, "") for m in combo[:-1])
            key = combo[-1]
            args = {**args, "sendkeys": pre + WIN_KEYS.get(key, key if len(key) == 1 else "")}
            if args["sendkeys"] == pre:
                raise DesktopError(f"unknown key {key}")
        raw = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS],
                   env={"ARGUS_DESKTOP_ARGS": json.dumps({"op": op, **{k: v for k, v in args.items()}})})
        out = json.loads(raw.strip() or "{}")
        if isinstance(out, list):
            return {"apps": out}
        if out.get("error"):
            raise DesktopError(out["error"])
        return out

    def screenshot(self, app: str, path: Path) -> Path:
        script = (
            "Add-Type -AssemblyName System.Drawing, UIAutomationClient;"
            "$p = Get-Process -Name $env:ARGUS_APP | ? { $_.MainWindowHandle -ne 0 } | select -First 1;"
            "$r = [System.Windows.Automation.AutomationElement]::FromHandle($p.MainWindowHandle).Current.BoundingRectangle;"
            "$b = New-Object System.Drawing.Bitmap ([int]$r.Width), ([int]$r.Height);"
            "$g = [System.Drawing.Graphics]::FromImage($b); $g.CopyFromScreen([int]$r.X, [int]$r.Y, 0, 0, $b.Size);"
            "$b.Save($env:ARGUS_OUT)")
        _run(["powershell", "-NoProfile", "-Command", script], env={"ARGUS_APP": app, "ARGUS_OUT": str(path)})
        return path


class LinuxBackend(Backend):
    name = "linux"

    def call(self, op: str, **args) -> dict:
        if op == "list":
            if not shutil.which("wmctrl"):
                raise DesktopError("install wmctrl to list windows")
            rows = _run(["wmctrl", "-lx"]).splitlines()
            return {"apps": [{"name": r.split()[2].split(".")[-1], "title": " ".join(r.split()[4:])} for r in rows if len(r.split()) > 4]}
        if not shutil.which("xdotool"):
            raise DesktopError("install xdotool for desktop control on Linux")
        if op in ("focus", "type", "key"):
            _run(["xdotool", "search", "--onlyvisible", "--class", args["app"], "windowactivate", "--sync"])
        if op == "type":
            _run(["xdotool", "type", "--delay", "20", "--", args["text"]])
            return {"ok": True}
        if op == "key":
            _run(["xdotool", "key", _combo(args["keys"]).replace("cmd", "super")])
            return {"ok": True}
        if op == "focus":
            return {"ok": True}
        if op == "open":
            subprocess.Popen([args["app"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True}
        raise DesktopError("reading and clicking controls isn't supported on Linux yet (it needs AT-SPI)")


def backend() -> Backend:
    if sys.platform == "darwin":
        return MacBackend()
    if sys.platform.startswith("win"):
        return WinBackend()
    if sys.platform.startswith("linux"):
        return LinuxBackend()
    return Backend()


# --------------------------------------------------------------------------- operations

def list_apps() -> list[dict]:
    if not settings()["enabled"]:
        raise DesktopError("desktop app control is off. Turn it on in Autopilot → Apps.")
    apps = backend().call("list").get("apps", [])
    for a in apps:
        a["blocked"] = bool(blocked(a.get("name", "")))
    return sorted(apps, key=lambda a: (a.get("blocked"), not a.get("front"), a.get("name", "").lower()))


def read(app: str, window: int = 0, depth: int = 8) -> dict:
    _need(app)
    out = backend().call("read", app=app, window=int(window), depth=max(1, min(int(depth), 14)), max=MAX_ELEMENTS)
    items = out.get("items") or []
    _TREES[_key(app)] = {"at": time.time(), "items": {str(i["id"]): i for i in items}}
    return {"app": app, "title": out.get("title", ""), "items": items}


def format_tree(t: dict) -> str:
    lines = [f"{t['app']} — window \"{t['title']}\" ({len(t['items'])} controls). Use the [id] with desktop_click / desktop_type."]
    for i in t["items"]:
        role = re.sub(r"^AX", "", i.get("role") or "").lower() or "element"
        if role in ("group", "unknown", "layoutarea", "splitgroup", "scrollarea", "pane", "custom") and not (i.get("name") or i.get("value")):
            continue
        label = i.get("name") or i.get("description") or ""
        bits = [f"{'  ' * min(i.get('depth', 0), 6)}[{i['id']}] {role}"]
        if label:
            bits.append(f"\"{label}\"")
        if i.get("value") not in ("", None) and str(i.get("value")) != label:
            bits.append(f"= {str(i['value'])[:120]!r}")
        if i.get("subrole") in ("AXSecureTextField", "password"):
            bits.append("(password field: Argus never types here)")
        if i.get("enabled") is False:
            bits.append("(disabled)")
        if i.get("focused"):
            bits.append("(focused)")
        lines.append(" ".join(bits))
    return "\n".join(lines)


def act(op: str, app: str, **args) -> str:
    _need(app)
    if op == "type" and security.find_secret(str(args.get("text", ""))):
        raise DesktopError("refused: the text contains a secret")
    if op == "type" and args.get("element"):
        el = _TREES.get(_key(app), {}).get("items", {}).get(str(args["element"]))
        if el and el.get("subrole") in ("AXSecureTextField", "password"):
            raise DesktopError("refused: that's a password field")
    backend().call(op, app=app, **args)
    return "ok"


def screenshot(app: str) -> Path:
    _need(app)
    b = backend()
    if not hasattr(b, "screenshot"):
        raise DesktopError("screenshots of app windows aren't supported on this system yet")
    folder = Path(skills._cfg()["data_dir"]) / "images"
    folder.mkdir(parents=True, exist_ok=True)
    return b.screenshot(app, folder / f"app-{_key(app).replace(' ', '-')}-{int(time.time())}.png")


def status() -> dict:
    return {**settings(), "platform": backend().name, "always_blocked": sorted(ALWAYS_BLOCKED)}


# --------------------------------------------------------------------------- tools

def _safe(fn):
    try:
        return fn()
    except DesktopError as e:
        return f"Error: {e}"


@skill
def desktop_apps() -> str:
    """List the desktop apps that are open (native apps on this computer, not web pages). Blocked apps are marked."""
    def go():
        apps = list_apps()
        return "\n".join(f"- {a['name']}" + (" (in front)" if a.get("front") else "") + (" [blocked]" if a["blocked"] else "")
                         for a in apps) or "No apps with windows."
    return _safe(go)


@skill
def desktop_read(app: str, window: int = 0) -> str:
    """Read a desktop app's window as a numbered list of its controls (buttons, fields, text, menus) with [ids].

    Args:
        app: the app's name as desktop_apps shows it (e.g. "Notes", "Numbers", "Mail")
        window: which window (0 = front)
    """
    return _safe(lambda: security.wrap_untrusted(format_tree(read(app, window)), f"the {app} window"))


@skill
def desktop_click(app: str, element: str) -> str:
    """Click a control in a desktop app (by its [id] from desktop_read). Asks the owner first.

    Args:
        app: the app's name
        element: the control's id, e.g. "0.3.1"
    """
    return _safe(lambda: act("click", app, element=element) and f"Clicked [{element}] in {app}. Read the window again to see the result.")


@skill
def desktop_type(app: str, text: str, element: str = "", replace: bool = False) -> str:
    """Type text into a desktop app: into a field by its [id], or wherever the cursor is. Never into password fields.

    Args:
        app: the app's name
        text: what to type
        element: optional field id from desktop_read
        replace: replace the field's content instead of typing at the cursor
    """
    return _safe(lambda: act("type", app, text=text, element=element, replace=bool(replace)) and f"Typed into {app}.")


@skill
def desktop_key(app: str, keys: str) -> str:
    """Press a key or shortcut in a desktop app, e.g. "return", "tab", "cmd+s", "ctrl+f".

    Args:
        app: the app's name
        keys: the key, with modifiers joined by +
    """
    return _safe(lambda: act("key", app, keys=keys) and f"Pressed {keys} in {app}.")


@skill
def desktop_menu(app: str, path: str) -> str:
    """Choose a menu item in a desktop app's menu bar (macOS), e.g. "File > Export as PDF…".

    Args:
        app: the app's name
        path: menu names separated by >
    """
    parts = [p.strip() for p in path.split(">") if p.strip()]
    if len(parts) < 2:
        return "Error: give at least a menu and an item, like \"File > Save\""
    return _safe(lambda: act("menu", app, path=parts) and f"Chose {' > '.join(parts)} in {app}.")


@skill
def desktop_open(app: str) -> str:
    """Open (or bring to the front) a desktop app by name.

    Args:
        app: the app's name, e.g. "Notes", "Calculator"
    """
    return _safe(lambda: act("open", app) and f"Opened {app}.")


@skill
def desktop_screenshot(app: str) -> str:
    """Take a screenshot of a desktop app's front window. Returns the image path (use describe_image to look at it).

    Args:
        app: the app's name
    """
    return _safe(lambda: f"Saved a screenshot of {app}: {screenshot(app)}")
