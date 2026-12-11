"""Entry point of the one-click desktop app (macOS .dmg, Windows .exe, Linux .AppImage).

Double-click: starts Argus on http://127.0.0.1:7860 and opens your browser, signed in with a one-time link. Opening
the app again while it runs just opens the browser. Quit from the web app (your name, bottom left > Quit Argus) or,
on Windows, by closing the Argus window.

The same executable also stands in for the programs a normal install has (see runtime.py): `Argus team start`,
`Argus --argus-mcp` and `Argus --argus-python`.
"""
from __future__ import annotations

import socket
import sys

PORT = 7860


def _running(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    from . import runtime

    runtime.gui_path()
    argv = sys.argv[1:]
    argv = [a for a in argv if not a.startswith("-psn_")]  # macOS adds a process serial number when opened from Finder
    if argv[:1] == [runtime.PY_FLAG]:
        runtime.python_main(argv[1:])
        return
    if argv[:1] == [runtime.MCP_FLAG]:
        from . import mcp_server

        sys.argv = ["argus-mcp", *argv[1:]]
        mcp_server.main()
        return
    from . import cli

    if argv and argv[0] in cli.SUBCOMMANDS:
        cli.main(argv)
        return
    if not argv and _running(PORT):  # already open: just show it
        runtime.open_browser(f"http://127.0.0.1:{PORT}")
        return
    from .webapp import server

    server.STATE["desktop"] = True
    sys.argv = ["argus-web", *argv]
    server.main()


if __name__ == "__main__":
    main()
