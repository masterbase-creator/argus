"""Drive: every report, document and attachment in one place.

Everything the team writes for you (run reports), every file they make (PDF, Word, Excel, PowerPoint, CSV, images
in your output folder) and every file you attached in a chat, listed together and grouped by project (team), goal,
teammate or type, with search. Files you add to the Drive go to your output folder, so agents can find them too
(`find_files`).

Nothing is copied: Drive is an index over the places Argus already keeps things.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from . import reports, skills

DOC_TYPES = {".pdf": "PDF", ".docx": "Word", ".doc": "Word", ".xlsx": "Excel", ".xls": "Excel", ".csv": "Spreadsheet",
             ".pptx": "Slides", ".md": "Text", ".txt": "Text", ".html": "Web page", ".json": "Data", ".png": "Image",
             ".jpg": "Image", ".jpeg": "Image", ".gif": "Image", ".webp": "Image", ".zip": "Archive"}
MAX_REPORTS = 1500
MAX_UPLOAD = 50 * 1024 * 1024


def uploads_dir() -> Path:
    d = Path(skills._cfg()["data_dir"]) / "workspace" / ".uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _kind_of(name: str) -> str:
    return DOC_TYPES.get(Path(name).suffix.lower(), "File")


_VERDICT = re.compile(r"^[^\w\n]*(APPROVE|REVISE)\b[^\w\n]*")


def _title(report: str) -> str:
    m = _VERDICT.match(report or "")
    if m:  # a goal-step review: "APPROVE\nGood list" reads as "Review: approved. Good list"
        rest = _title(report[m.end():])
        verdict = "approved" if m.group(1).upper() == "APPROVE" else "changes asked"
        return (f"Review: {verdict}" + ("" if rest == "Report" else f". {rest[:1].upper()}{rest[1:]}"))[:120]
    for line in (report or "").splitlines():
        t = re.sub(r"^[#>*\-\s]+|\*\*", "", line).strip()
        if len(t) > 3:
            return t[:120]
    return "Report"


def _excerpt(report: str) -> str:
    m = _VERDICT.match(report or "")
    report = report[m.end():] if m else report
    lines = (report or "").splitlines()
    for i, line in enumerate(lines):
        if len(re.sub(r"^[#>*\-\s]+|\*\*", "", line).strip()) > 3:
            lines = lines[i + 1:]
            break
    return re.sub(r"[*#`]+|\s+", " ", " ".join(lines)).strip()[:220]


def _context():
    """Who made what: run id -> (agent, project, goal)."""
    from . import goals, team

    agents = {a["id"]: a for a in team.roster()}
    teams = {t["id"]: t for t in team.teams()}
    run_goal: dict[str, dict] = {}
    for g in goals.goals():
        for s in g.get("steps", []):
            for rid in [s.get("run_id"), *(s.get("runs") or [])]:
                if rid:
                    run_goal[rid] = {"id": g["id"], "title": g["title"]}
    return agents, teams, run_goal


def _project(agent_id: str, agents: dict, teams: dict) -> dict:
    a = agents.get(agent_id)
    if not a:
        return {"id": "", "name": "You"} if agent_id in ("owner", "", None) else {"id": "", "name": "Other"}
    t = teams.get(a.get("team")) or next(iter(teams.values()), {"id": "", "name": "Your company"})
    return {"id": t["id"], "name": t["name"]}


def items(q: str = "", kind: str = "all") -> list[dict]:
    """Every report, file and attachment, newest first."""
    from .documents import output_dir

    agents, teams, run_goal = _context()
    words = [w for w in re.findall(r"\w+", (q or "").lower()) if len(w) > 1]
    match = lambda *hay: all(w in " ".join(h or "" for h in hay).lower() for w in words)
    out, made_by = [], {}
    for _, r in zip(range(MAX_REPORTS), reports._iter()):
        if r.get("status") not in ("ok", "error", "failed", "limited") or not r.get("report"):
            continue
        proj = _project(r.get("agent"), agents, teams)
        goal = run_goal.get(r["id"])
        for f in r.get("files") or []:
            made_by.setdefault(f, (r, proj, goal))
        if kind in ("all", "reports") and match(r.get("report"), r.get("agent"), proj["name"], goal and goal["title"]):
            a = agents.get(r.get("agent")) or {}
            out.append({"type": "report", "id": r["id"], "name": _title(r["report"]), "kind": "Report",
                        "agent": r.get("agent"), "agent_title": a.get("title") or r.get("agent"), "project": proj,
                        "goal": goal, "date": r.get("finished") or r.get("started") or "", "files": r.get("files") or [],
                        "status": r.get("status"), "excerpt": _excerpt(r["report"])})
    if kind in ("all", "files"):
        folder = output_dir()
        for p in folder.iterdir():
            if not p.is_file() or p.name.startswith("."):
                continue
            r, proj, goal = made_by.get(p.name, (None, {"id": "", "name": "You"}, None))
            if not match(p.name, r and r.get("report"), proj["name"], goal and goal["title"]):
                continue
            st = p.stat()
            a = agents.get(r.get("agent")) if r else None
            out.append({"type": "file", "id": p.name, "name": p.name, "kind": _kind_of(p.name), "size": st.st_size,
                        "agent": r.get("agent") if r else "owner", "agent_title": (a or {}).get("title") or ("You" if not r else r.get("agent")),
                        "project": proj, "goal": goal, "report": r["id"] if r else None,
                        "date": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                        "url": f"/api/files/{p.name}"})
    if kind in ("all", "uploads"):
        for p in uploads_dir().iterdir():
            if not p.is_file() or p.name.startswith(".") or not match(p.name):
                continue
            st = p.stat()
            shown = re.sub(r"^[0-9a-f]{8}-", "", p.name)
            out.append({"type": "upload", "id": p.name, "name": shown, "kind": _kind_of(shown), "size": st.st_size,
                        "agent": "owner", "agent_title": "You", "project": {"id": "", "name": "Your attachments"},
                        "goal": None, "date": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                        "url": f"/api/drive/upload/{p.name}"})
    return sorted(out, key=lambda i: i["date"], reverse=True)


def grouped(q: str = "", kind: str = "all", by: str = "project") -> dict:
    rows = items(q, kind)
    key = {"project": lambda i: (i["project"]["id"] or i["project"]["name"], i["project"]["name"]),
           "goal": lambda i: (str(i["goal"]["id"]), i["goal"]["title"]) if i.get("goal") else ("", "Not part of a goal"),
           "agent": lambda i: (i.get("agent") or "", i.get("agent_title") or "You"),
           "type": lambda i: (i["kind"], i["kind"])}.get(by) or (lambda i: ("", "Everything"))
    groups: dict[str, dict] = {}
    for i in rows:
        k, label = key(i)
        g = groups.setdefault(k, {"key": k, "label": label, "items": []})
        g["items"].append(i)
    out = sorted(groups.values(), key=lambda g: g["items"][0]["date"], reverse=True)
    return {"groups": out, "total": len(rows),
            "counts": {t: sum(1 for i in rows if i["type"] == t) for t in ("report", "file", "upload")}}


def upload_path(name: str) -> Path | None:
    """A chat attachment, by its stored name only (no paths)."""
    if not name or name != Path(name).name or name.startswith("."):
        return None
    p = uploads_dir() / name
    try:
        real = p.resolve(strict=True)
    except OSError:
        return None
    return real if real.parent == uploads_dir().resolve() and real.is_file() else None


def add_file(name: str, data: bytes) -> dict:
    """A file you add to the Drive: saved in your output folder (never overwriting)."""
    from . import security
    from .documents import output_dir

    if len(data) > MAX_UPLOAD:
        raise ValueError("file too large (50 MB max)")
    stem = re.sub(r"[^A-Za-z0-9 _.()-]+", "", Path(name or "file").stem).strip(" .-_")[:80] or "file"
    ext = re.sub(r"[^A-Za-z0-9.]", "", Path(name or "").suffix)[:10].lower()
    if ext in (".app", ".command", ".sh", ".exe", ".bat", ".scpt", ".pkg", ".dmg"):
        raise ValueError("programs can't be added to the Drive")
    folder = output_dir()
    p, n = folder / f"{stem}{ext}", 1
    while p.exists():
        n += 1
        p = folder / f"{stem} ({n}){ext}"
    security._deny_check(str(p), p.name)
    p.write_bytes(data)
    p.chmod(0o600)
    return {"name": p.name, "url": f"/api/files/{p.name}"}
