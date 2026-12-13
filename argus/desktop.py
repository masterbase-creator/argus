"""Entry point of the one-click desktop app (macOS .dmg, Windows .exe, Linux .AppImage).

Double-click: Argus opens in its own window (WebKit on macOS, WebView2 on Windows, GTK or Qt on Linux), already
signed in, with a real menu bar:

    File      New chat (Cmd/Ctrl+N)                       Go        Chat · Team · Board · Approvals · Leads
    You       Profile · Memory · Knowledge · Skills · Security       Help      Guide · Use cases · Report a problem

Closing the window (or Cmd+Q) quits Argus. Teammates you started keep working in the background, as before.
If no native window is possible (a Linux without GTK/Qt), Argus falls back to opening your browser.

The same executable also stands in for the programs a normal install has (see runtime.py): `Argus team start`,
`Argus --argus-mcp` and `Argus --argus-python`.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time

PORT = int(os.environ.get("ARGUS_PORT") or 7860)
REPO = "https://github.com/masterbase-creator/argus"


def _running(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _serve() -> str:
    """Start the web app on a background thread; return a one-time sign-in link for the window."""
    import uvicorn

    from . import agentskills
    from .webapp import server

    server.STATE["desktop"] = True
    server.configure_access(PORT)
    link = server.magic_link(PORT)
    srv = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=PORT, server_header=False,
                                        log_level="warning"))
    threading.Thread(target=srv.run, name="argus-web", daemon=True).start()
    for _ in range(300):
        if srv.started:
            break
        time.sleep(0.05)
    threading.Thread(target=agentskills.ensure_installed, daemon=True).start()
    from . import updater

    updater.background()  # checks GitHub for a new version now and then (Settings > General > Updates)
    return link


def _menu(win) -> list:
    import webbrowser

    from webview.menu import Menu, MenuAction, MenuSeparator

    # run_js, not evaluate_js: evaluate_js wraps the code in eval(), which Argus' Content-Security-Policy forbids.
    js = lambda code: (lambda: win.run_js(code))  # noqa: E731
    view = lambda v: js(f"window.showView && showView({v!r})")  # noqa: E731
    drawer = lambda t: js(f"openDrawer({t!r})")  # noqa: E731
    web = lambda url: (lambda: webbrowser.open(url))  # noqa: E731
    return [
        Menu("File", [MenuAction("New chat", js("showView && showView('chat'); newChat()")),
                      MenuSeparator(),
                      MenuAction("Reload", js("location.reload()"))]),
        Menu("Go", [MenuAction("Chat", view("chat")), MenuAction("Team", view("team")),
                    MenuAction("Board", view("board")), MenuAction("Approvals", view("approvals")),
                    MenuAction("Drive", view("drive")), MenuSeparator(), MenuAction("Leads", view("leads")),
                    MenuAction("Browser", view("browser")), MenuAction("Settings", view("settings"))]),
        Menu("You", [MenuAction("Profile", drawer("profile")), MenuAction("Memory", drawer("memory")),
                     MenuAction("Knowledge", drawer("notes")), MenuAction("Skills", drawer("skills")),
                     MenuSeparator(), MenuAction("Security and privacy", js("openSecurity()"))]),
        Menu("Help", [MenuAction("Guide", web(REPO + "#readme")),
                      MenuAction("Use cases", web(REPO + "/blob/main/docs/USE_CASES.md")),
                      MenuAction("Report a problem", web(REPO + "/issues/new/choose"))]),
    ]


def _window(url: str) -> bool:
    """Show Argus in a native window until it is closed. False if this computer can't show one."""
    try:
        import webview
    except Exception:
        return False
    from . import skills

    webview.settings["ALLOW_DOWNLOADS"] = True  # exports, reports and files you download from chat
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    store = os.path.join(skills._cfg()["data_dir"], "window")
    os.makedirs(store, mode=0o700, exist_ok=True)
    win = webview.create_window("Argus", url, width=1320, height=880, min_size=(760, 520),
                                background_color="#0f0f14", text_select=True, zoomable=True)
    try:
        webview.start(menu=_menu(win), private_mode=False, storage_path=store)
    except Exception as e:
        print(f"Argus: couldn't open a native window ({e}); using your browser instead.", file=sys.stderr)
        return False
    return True


def main() -> None:
    from . import runtime

    runtime.utf8_console()
    runtime.gui_path()
    if sys.platform == "win32":  # taskbar, toasts and the Start menu shortcut all show as Argus
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Argus.Desktop")
        except Exception:
            pass
    argv = sys.argv[1:]
    argv = [a for a in argv if not a.startswith("-psn_")]  # macOS adds a process serial number when opened from Finder
    if argv[:1] == [runtime.PY_FLAG]:
        runtime.python_main(argv[1:])
        return
    if argv[:1] == ["--argus-notify"]:  # a notification posted by the app, so it shows Argus's icon (argus/notify.py)
        from . import notify

        if len(argv) >= 3 and notify._in_app_bundle():
            notify.post_native(argv[1], argv[2], wait=5)
        return
    if argv[:1] == [runtime.MCP_FLAG]:
        from . import mcp_server

        sys.argv = ["argus-mcp", *argv[1:]]
        mcp_server.main()
        return
    if argv[:1] == ["--argus-playwright"]:  # `argus browser install` inside the app: Playwright's own installer
        from playwright.__main__ import main as pw_main

        sys.argv = ["playwright", *argv[1:]]
        pw_main()
        return
    from . import cli

    if argv and argv[0] in cli.SUBCOMMANDS:
        cli.main(argv)
        return
    if not argv and _running(PORT):  # Argus already runs (e.g. `argus-web` in a terminal): show it, password sign-in
        if not _window(f"http://127.0.0.1:{PORT}/"):
            runtime.open_browser(f"http://127.0.0.1:{PORT}")
        return
    if not argv and os.environ.get("ARGUS_NO_WINDOW") != "1":
        from . import skills
        from .config import load_config

        skills.configure(load_config())
        link = _serve()
        if _window(link):
            from . import updater

            updater.install_on_quit()  # "Install automatically": a downloaded, verified update goes in now
            os._exit(0)  # window closed or Cmd+Q: stop Argus
        runtime.open_browser(link)  # no native window here: the browser it is
        threading.Event().wait()
        return
    from .webapp import server

    server.STATE["desktop"] = True
    sys.argv = ["argus-web", *argv]
    server.main()


if __name__ == "__main__":
    main()
