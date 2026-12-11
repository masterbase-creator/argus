"""Agent Skills (the open standard from agentskills.io): folders with a SKILL.md of instructions plus scripts and
resources, which the model loads only when a task needs them.

Argus installs Anthropic's open-source skills from github.com/anthropics/skills by default, pinned to a reviewed
commit, and you can add your own. The model sees one line per skill (name and description) and calls `use_skill`
to read the full instructions when a task matches. Skill scripts run with `run_python` in the code sandbox.

Licensing: only skills whose LICENSE.txt is Apache 2.0 are installed. Anthropic's document skills (docx, pdf, pptx,
xlsx) are proprietary ("source-available"): their licence forbids copying them outside Anthropic's services, so Argus
never downloads them. Argus has its own open-source tools for those formats instead (make_pdf, make_docx, make_xlsx,
make_pptx in documents.py; read_file reads them all).

Where they live: `<data_dir>/workspace/.skills/<source>/<name>/`. Every sandbox backend mounts that folder
read-only (Docker at /skills, the OS sandboxes at its real path), so code can run a skill's scripts but can never
change a skill's instructions for a later run. Syncing uses git with your config, hooks and credential helpers
switched off, refuses symlinks, and caps the size.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime
from pathlib import Path

import yaml

from . import security
from .skills import _cfg, skill, store

REPO = "https://github.com/anthropics/skills"
PIN = "dbd4588f9e1033efb41dad4bef2f7947c8993d44"  # reviewed 2026-10-16; `argus skills update` moves to the latest
APACHE_RE = re.compile(r"Apache License\s+Version 2\.0", re.I)
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MAX_SKILL_BYTES = 12_000_000
MAX_FILE_READ = 60_000
_FILE_PROTOCOL = "never"  # tests only
# How each skill fits Argus' runtime (offline sandbox, no browser, no Node). Shown to the model with the skill.
NOTES = {
    "web-artifacts-builder": "In Argus the sandbox has no Node and no network, so npm/pnpm steps can't run. Build a single "
                             "self-contained HTML file instead (inline CSS/JS) and save it with share_file.",
    "webapp-testing": "Playwright and a browser aren't in Argus' sandbox, so its scripts can't run here. Use the guidance "
                      "to plan tests, or ask the owner to run them.",
    "skill-creator": "Its eval scripts call the claude CLI, which the sandbox can't reach. Use it to write and improve "
                     "SKILL.md files; the owner adds them under Skills > Your skills.",
    "mcp-builder": "Use it to design and write MCP servers. Code can be checked with run_python, but it can't install "
                   "packages or reach the network.",
    "algorithmic-art": "p5.js loads from a CDN, which the sandbox can't reach: write the final HTML file, save it with "
                       "share_file, and the owner opens it in a browser.",
    "slack-gif-creator": "Run its Python helpers with run_python (Pillow, NumPy and imageio are installed). Save the GIF "
                         "with share_file.",
    "canvas-design": "Render with Python in the sandbox (Pillow, ReportLab and Matplotlib are installed; the fonts are in "
                     "the skill's canvas-fonts folder). Save the PNG or PDF with share_file.",
}
_lock = threading.Lock()


# --------------------------------------------------------------------------- where

def root() -> Path:
    return Path(_cfg()["data_dir"]) / "workspace" / ".skills"


def sandbox_root() -> str:
    """The skills folder as code inside the sandbox sees it."""
    from .sandbox import pick_backend

    return "/skills" if pick_backend(_cfg()) == "docker" else str(root().resolve())


# --------------------------------------------------------------------------- reading skills

def _frontmatter(text: str) -> tuple[dict, str]:
    m = re.match(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", text, re.S)
    if not m:
        return {}, text
    try:
        meta = yaml.safe_load(m[1]) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), m[2]


def _scan(source: str, base: Path) -> list[dict]:
    out = []
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir()):
        md = d / "SKILL.md"
        if d.is_symlink() or not d.is_dir() or not md.is_file():
            continue
        meta, _ = _frontmatter(md.read_text(errors="replace")[:200_000])
        name = str(meta.get("name") or d.name).strip()
        if not NAME_RE.match(name):
            continue
        desc = re.sub(r"\s+", " ", str(meta.get("description") or "")).strip()
        out.append({"name": name, "description": desc[:1024], "source": source, "path": d, "folder": d.name,
                    "license": "Apache-2.0" if source == "anthropic" else str(meta.get("license") or "yours")[:60]})
    return out


def catalog(include_disabled: bool = False) -> list[dict]:
    """Every installed skill: Anthropic's (pinned), then yours. Yours win a name clash."""
    found: dict[str, dict] = {}
    for source in ("anthropic", "custom"):
        for s in _scan(source, root() / source):
            found[s["name"]] = s
    off = set((store().get("skill_prefs", {}) or {}).get("disabled", []))
    items = sorted(found.values(), key=lambda s: (s["source"] != "custom", s["name"]))
    for s in items:
        s["enabled"] = s["name"] not in off
    return items if include_disabled else [s for s in items if s["enabled"]]


def get(name: str) -> dict | None:
    return next((s for s in catalog() if s["name"] == name), None)


def set_enabled(name: str, on: bool) -> None:
    def upd(p):
        off = set(p.get("disabled", []))
        off.discard(name) if on else off.add(name)
        p["disabled"] = sorted(off)

    store().update("skill_prefs", upd, {})


def prompt_block(limit: int = 6000) -> str:
    """The short list the model always sees. Full instructions load only through use_skill."""
    items = catalog()
    if not items:
        return ""
    lines = ["Agent skills: instruction packs for specialised tasks. When a request matches one, call use_skill(name) "
             "FIRST and follow its instructions; they override your defaults for that task. Skills:"]
    size = len(lines[0])
    for s in items:
        line = f"- {s['name']}: {s['description'][:300]}"
        if size + len(line) > limit:
            lines.append("- (more: call use_skill with a name from the Skills list)")
            break
        lines.append(line)
        size += len(line)
    return "\n".join(lines)


def _files(base: Path, limit: int = 200) -> list[str]:
    out = []
    for p in sorted(base.rglob("*")):
        if p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts:
            out.append(str(p.relative_to(base)))
            if len(out) >= limit:
                out.append("…")
                break
    return out


@skill
def use_skill(name: str) -> str:
    """Load an agent skill's full instructions (see the Agent skills list in your instructions). Call this before
    doing a task the skill covers, then follow what it says.

    Args:
        name: the skill's name, e.g. "canvas-design"
    """
    s = get(str(name).strip())
    if not s:
        names = ", ".join(x["name"] for x in catalog()) or "none installed"
        return f"No enabled skill called {name!r}. Installed: {names}."
    _, body = _frontmatter((s["path"] / "SKILL.md").read_text(errors="replace"))
    where = f"{sandbox_root()}/{s['source']}/{s['folder']}"
    files = [f for f in _files(s["path"]) if f != "SKILL.md"]
    note = NOTES.get(s["name"], "")
    return (f"# Skill: {s['name']} ({'Anthropic, Apache-2.0' if s['source'] == 'anthropic' else 'your own skill'})\n\n"
            f"How to use it in Argus:\n- Read any file it mentions with read_skill_file(\"{s['name']}\", \"<path>\").\n"
            f"- Its files are read-only inside the code sandbox at {where}/ . Run its scripts with run_python, e.g.\n"
            f"  import subprocess, sys; print(subprocess.run([sys.executable, \"{where}/scripts/x.py\", \"arg\"], capture_output=True, text=True))\n"
            f"  or put {where} on sys.path and import its modules. Write outputs to the working directory.\n"
            f"- There is no network and no shell outside run_python. Save finished files for the owner with share_file.\n"
            + (f"- Note: {note}\n" if note else "")
            + (f"\nFiles in this skill: {', '.join(files[:60])}{' …' if len(files) > 60 else ''}\n" if files else "")
            + f"\n---\n\n{body.strip()[:40000]}")


@skill
def read_skill_file(name: str, path: str) -> str:
    """Read a file that belongs to an agent skill (a reference doc, template or script it points you to).

    Args:
        name: the skill's name
        path: the file's path inside the skill, e.g. "reference/forms.md"
    """
    s = get(str(name).strip())
    if not s:
        return f"No enabled skill called {name!r}."
    base = s["path"].resolve()
    target = (base / str(path).lstrip("/")).resolve()
    if base not in target.parents or target.is_symlink() or not target.is_file():
        return "Not found (only files inside that skill can be read)."
    data = target.read_bytes()
    if b"\0" in data[:4096]:
        return f"{path} is a binary file ({len(data) // 1024} KB); use it from the sandbox at {sandbox_root()}/{s['source']}/{s['folder']}/{path}"
    text = data.decode("utf-8", "replace")
    return text[:MAX_FILE_READ] + (f"\n\n[…truncated; {len(text) - MAX_FILE_READ} more characters]" if len(text) > MAX_FILE_READ else "")


@skill
def share_file(path: str, name: str = "") -> str:
    """Hand a file you made in the sandbox working directory to the owner: it's copied to their output folder and
    gets a download link. For images, GIFs, PDFs, HTML pages, documents, spreadsheets, slides, CSV and similar.

    Args:
        path: the file's path in the working directory, e.g. "out/poster.png"
        name: optional new file name
    """
    from .documents import _unique, output_dir, safe_name

    ws = (Path(_cfg()["data_dir"]) / "workspace").resolve()
    raw = str(path).strip()
    if raw.startswith("/work/"):  # the Docker sandbox's name for the working directory
        raw = raw[len("/work/"):]
    elif raw.startswith(str(ws) + "/"):
        raw = raw[len(str(ws)) + 1:]
    src = (ws / raw.lstrip("/")).resolve()
    if ws not in src.parents or not src.is_file() or src.is_symlink() or root().resolve() in src.parents:
        return "Not shared: give a file inside the working directory."
    ext = src.suffix.lower()
    if ext not in SHARE_EXT:
        return f"Not shared: {ext or 'files without an extension'} can't be shared (allowed: {', '.join(sorted(SHARE_EXT))})."
    if src.stat().st_size > 100_000_000:
        return "Not shared: larger than 100 MB."
    if ext in TEXT_EXT and security.find_secret(src.read_text(errors="replace")[:2_000_000]):
        return "Not shared: the file contains something that looks like a secret."
    dest = _unique(output_dir() / safe_name(name or src.name, ext))
    shutil.copyfile(src, dest)
    shown = str(dest).replace(str(Path.home()), "~", 1)
    return f"Shared: {shown}\nDownload: [/api/files/{dest.name}](/api/files/{dest.name})"


SHARE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf", ".html", ".md", ".txt", ".csv", ".json", ".docx",
             ".xlsx", ".pptx", ".mp4", ".zip"}
TEXT_EXT = {".svg", ".html", ".md", ".txt", ".csv", ".json"}


# --------------------------------------------------------------------------- installing and updating

def _git(args: list[str], cwd: Path, timeout: int = 180) -> subprocess.CompletedProcess:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(cwd), "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "4",
           "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": "/dev/null",
           "GIT_CONFIG_KEY_1": "core.symlinks", "GIT_CONFIG_VALUE_1": "false",
           "GIT_CONFIG_KEY_2": "protocol.file.allow", "GIT_CONFIG_VALUE_2": _FILE_PROTOCOL,
           "GIT_CONFIG_KEY_3": "credential.helper", "GIT_CONFIG_VALUE_3": ""}
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def latest_commit(repo: str = REPO) -> str:
    r = _git(["ls-remote", repo, "HEAD"], Path(tempfile.gettempdir()), timeout=60)
    m = re.match(r"([0-9a-f]{40})\s", r.stdout or "")
    if not m:
        raise RuntimeError(f"couldn't reach {repo}: {(r.stderr or '').strip()[:200]}")
    return m[1]


def sync(commit: str = PIN, repo: str = REPO) -> dict:
    """Install Anthropic's Apache-licensed skills at `commit`. Replaces the previous set atomically."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("commit must be a full 40-character sha")
    with _lock, tempfile.TemporaryDirectory(prefix="argus-skills-") as tmp:
        work = Path(tmp) / "repo"
        work.mkdir()
        for args in (["init", "-q"], ["remote", "add", "origin", repo], ["fetch", "-q", "--depth", "1", "origin", commit],
                     ["checkout", "-q", "FETCH_HEAD"]):
            r = _git(args, work)
            if r.returncode:
                raise RuntimeError(f"git {args[0]} failed: {(r.stderr or r.stdout).strip()[:300]}")
        head = _git(["rev-parse", "HEAD"], work).stdout.strip()
        if head != commit:
            raise RuntimeError("fetched commit doesn't match the requested one")
        staged = Path(tmp) / "anthropic"
        staged.mkdir()
        installed, skipped = [], {}
        for d in sorted((work / "skills").iterdir()) if (work / "skills").is_dir() else []:
            if not d.is_dir() or d.is_symlink() or not (d / "SKILL.md").is_file():
                continue
            lic = d / "LICENSE.txt"
            if not lic.is_file() or not APACHE_RE.search(lic.read_text(errors="replace")[:2000]):
                skipped[d.name] = "proprietary licence" if lic.is_file() else "no licence file"
                continue
            if not NAME_RE.match(d.name):
                skipped[d.name] = "bad name"
                continue
            size = sum(p.stat().st_size for p in d.rglob("*") if p.is_file() and not p.is_symlink())
            if size > MAX_SKILL_BYTES:
                skipped[d.name] = "too large"
                continue
            shutil.copytree(d, staged / d.name, symlinks=False, ignore=_no_links)
            installed.append(d.name)
        if not installed:
            raise RuntimeError("no installable skills found at that commit")
        dest = root() / "anthropic"
        dest.parent.mkdir(parents=True, exist_ok=True)
        old = dest.with_name(".anthropic-old")
        _rmtree(old)
        if dest.exists():
            dest.rename(old)
        shutil.move(str(staged), dest)
        _rmtree(old)
        _readonly(dest)
    info = {"commit": commit, "repo": repo, "synced": datetime.now().isoformat(timespec="seconds"), "installed": installed,
            "skipped": skipped}
    store().put("skills_installed", info)
    security.AuditLog(store()).record("skills_sync", commit=commit, installed=",".join(installed))
    return info


def _no_links(directory: str, names: list[str]) -> list[str]:
    return [n for n in names if os.path.islink(os.path.join(directory, n)) or n in (".git", "__pycache__")]


def _rmtree(path: Path) -> None:
    """Remove a skill folder (they're kept read-only, so make them writable first)."""
    if not path.exists():
        return
    for p in [path, *path.rglob("*")]:
        if not p.is_symlink():
            try:
                os.chmod(p, 0o755 if p.is_dir() else 0o644)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


def _readonly(path: Path) -> None:
    for p in [path, *path.rglob("*")]:
        try:
            os.chmod(p, 0o555 if p.is_dir() else 0o444)
        except OSError:
            pass


def status() -> dict:
    info = store().get("skills_installed", {}) or {}
    return {**info, "pinned": PIN, "installed_now": [s["name"] for s in catalog(True) if s["source"] == "anthropic"]}


def ensure_installed(background: bool = True) -> None:
    """First run: install the default skills (in the background, so startup isn't blocked)."""
    if (root() / "anthropic").is_dir() or store().get("skills_installed") or not shutil.which("git"):
        return

    def go():
        try:
            sync()
        except Exception as e:
            security.AuditLog(store()).record("skills_sync_failed", reason=str(e)[:300])

    threading.Thread(target=go, daemon=True).start() if background else go()


def add_custom(name: str, files: dict[str, bytes]) -> dict:
    """Add one of your own skills (from an uploaded .zip or SKILL.md). `files` maps relative paths to contents."""
    if "SKILL.md" not in files:
        raise ValueError("a skill needs a SKILL.md at its top level")
    meta, _ = _frontmatter(files["SKILL.md"].decode("utf-8", "replace"))
    name = str(meta.get("name") or name).strip().lower()
    if not NAME_RE.match(name):
        raise ValueError("the skill's name must be lowercase letters, digits and hyphens")
    if not str(meta.get("description") or "").strip():
        raise ValueError("SKILL.md needs a description in its frontmatter (it tells the model when to use the skill)")
    if sum(len(v) for v in files.values()) > MAX_SKILL_BYTES:
        raise ValueError("that skill is larger than 12 MB")
    dest = root() / "custom" / name
    with tempfile.TemporaryDirectory(prefix="argus-skill-") as tmp:
        stage = Path(tmp) / name
        for rel, data in files.items():
            parts = Path(rel).parts
            if not rel or rel.startswith("/") or ".." in parts or any(p.startswith(".") for p in parts):
                raise ValueError(f"bad file path in the skill: {rel!r}")
            p = stage / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        _rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(stage), dest)
        _readonly(dest)
    security.AuditLog(store()).record("skill_added", name=name)
    return next(s for s in catalog(True) if s["name"] == name)


def remove_custom(name: str) -> bool:
    dest = root() / "custom" / name
    if not NAME_RE.match(name) or not dest.is_dir():
        return False
    _rmtree(dest)
    return True
