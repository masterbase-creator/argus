"""Build the one-click desktop download for this computer's platform.

    python packaging/build.py

Output in dist/ (the names the README download links point to):
    macOS Apple Silicon  Argus-macOS-AppleSilicon.dmg
    macOS Intel          Argus-macOS-Intel.dmg
    Windows              Argus-Windows-Setup.exe   (needs Inno Setup's iscc on PATH)
    Linux                Argus-Linux-x86_64.AppImage (needs appimagetool on PATH)

Each platform is built on that platform (the release workflow does all four on GitHub's machines).
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
sys.path.insert(0, str(ROOT))
VERSION = __import__("argus").__version__


def run(*cmd: str, **kw) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def pyinstaller() -> None:
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(DIST),
        "--workpath", str(ROOT / "build"), str(ROOT / "packaging" / "argus.spec"))


def mac() -> Path:
    arch = "AppleSilicon" if platform.machine() == "arm64" else "Intel"
    out = DIST / f"Argus-macOS-{arch}.dmg"
    stage = DIST / "dmg"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir()
    run("ditto", str(DIST / "Argus.app"), str(stage / "Argus.app"))
    os.symlink("/Applications", stage / "Applications")
    out.unlink(missing_ok=True)
    run("hdiutil", "create", "-volname", "Argus", "-srcfolder", str(stage), "-ov", "-format", "UDZO", str(out))
    shutil.rmtree(stage)
    return out


def windows() -> Path:
    iscc = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    run(iscc, f"/DVersion={VERSION}", f"/DSource={DIST / 'Argus'}", f"/O{DIST}", str(ROOT / "packaging" / "windows.iss"))
    return DIST / "Argus-Windows-Setup.exe"


def linux() -> Path:
    appdir = DIST / "Argus.AppDir"
    shutil.rmtree(appdir, ignore_errors=True)
    shutil.copytree(DIST / "Argus", appdir / "usr" / "lib" / "argus")
    shutil.copy(ROOT / "packaging" / "argus.png", appdir / "argus.png")
    (appdir / "argus.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Argus\nGenericName=Personal Digital Workforce\n"
        "Comment=Your own AI team on your computer\nExec=argus\nIcon=argus\nStartupWMClass=Argus\n"
        "Categories=Office;Utility;\nTerminal=false\n")
    apprun = appdir / "AppRun"
    apprun.write_text('#!/bin/sh\nHERE="$(dirname "$(readlink -f "$0")")"\nexec "$HERE/usr/lib/argus/Argus" "$@"\n')
    apprun.chmod(0o755)
    out = DIST / "Argus-Linux-x86_64.AppImage"
    run(shutil.which("appimagetool") or "appimagetool", str(appdir), str(out), env={**os.environ, "ARCH": "x86_64"})
    return out


if __name__ == "__main__":
    pyinstaller()
    if "--app-only" in sys.argv:
        sys.exit(0)
    made = {"darwin": mac, "win32": windows}.get(sys.platform, linux)()
    print(f"\nBuilt {made} ({made.stat().st_size / 1e6:.0f} MB)")
