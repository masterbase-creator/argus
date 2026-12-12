# PyInstaller recipe for the one-click desktop app. Build with:  python packaging/build.py
# macOS: dist/Argus.app (put in a .dmg)   Windows: dist/Argus/Argus.exe   Linux: dist/Argus/ (put in an AppImage)
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
ICON = {"darwin": "argus.icns", "win32": "argus.ico"}.get(sys.platform, "argus.png")

datas = [
    (str(ROOT / "argus" / "webapp" / "static"), "argus/webapp/static"),
    (str(ROOT / "sandbox"), "sandbox"),
    (str(ROOT / "argus.example.yaml"), "."),
]
hidden = []
# data files the libraries load at runtime: model lists, tokenizers, Word/PowerPoint templates, PDF fonts, the
# file-type model markitdown uses, certificates
for pkg in ("litellm", "tiktoken", "tokenizers", "ddgs", "trafilatura", "justext", "certifi", "mcp", "docx", "pptx",
            "openpyxl", "fpdf", "magika", "markitdown", "courlan", "htmldate", "dateparser", "tld",
            "playwright"):  # playwright: its driver (Node + the Playwright server) that drives Chrome
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass
for pkg in ("argus", "litellm", "uvicorn", "keyring.backends", "tiktoken_ext", "ddgs", "mcp", "markitdown", "magika",
            "playwright", "webview", "websockets", "UserNotifications"):
    try:
        hidden += collect_submodules(pkg)
    except Exception:
        pass

a = Analysis(
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "IPython", "PyInstaller"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [("X utf8_mode=1", None, "OPTION")],  # UTF-8 everywhere, also on Windows
    exclude_binaries=True,
    name="Argus",
    icon=str(ROOT / "packaging" / ICON),
    console=sys.platform == "win32",  # Windows: a small window shows the sign-in link; close it to stop Argus
    argv_emulation=False,
    target_arch=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Argus")
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Argus.app",
        icon=str(ROOT / "packaging" / "argus.icns"),
        bundle_identifier="dev.argus.desktop",
        info_plist={"CFBundleName": "Argus", "CFBundleDisplayName": "Argus",
                    "CFBundleShortVersionString": __import__("argus").__version__,
                    "CFBundleVersion": __import__("argus").__version__,
                    "NSHumanReadableCopyright": "Argus · open source (AGPL-3.0)",
                    "LSApplicationCategoryType": "public.app-category.productivity",
                    "NSHighResolutionCapable": True, "LSMinimumSystemVersion": "11.0",
                    "NSUserNotificationAlertStyle": "banner",
                    "NSAppleEventsUsageDescription": "Argus operates the apps you allow in Settings → Desktop apps, "
                                                     "and only after you approve each action."},
    )
