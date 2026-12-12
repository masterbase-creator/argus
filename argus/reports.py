"""The team's long-term memory: every run report kept forever, searchable, plus a chat thread per teammate.

* Archive: each finished run is copied into a monthly record (`archive_2026-10`, encrypted like everything else).
  The quick "recent runs" list stays small for the UI; the archive is never trimmed. A 13-agent team at full
  speed writes a few MB a month.
* Search: plain keyword scoring over title, agent, date and report, newest first, with filters for agent, status
  and age. No model and no index to go stale, and it finds "the Lisbon report" months later.
* Files: PDFs and other documents an agent made are linked from its report, so finding the report finds the file.
* Threads: each teammate has a chat thread. Your messages become tasks for that teammate; its reports come back as
  replies, scheduled runs included, so the thread is that teammate's whole history with you.

Reports were written by agents that read the web, so search results are fenced as untrusted when an agent reads
them (TOOL_RISK "net").
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from . import security
from .skills import skill, store

FILE_RE = re.compile(r"/api/files/([A-Za-z0-9 _.()\-]+\.(?:pdf|md|csv|txt|html|json|png|jpg|jpeg|docx|xlsx|pptx))")
THREAD_MAX = 400
FINAL = ("ok", "error", "timeout", "limited", "needs_setup", "skipped")


def _month(iso: str) -> str:
    return "archive_" + (iso or datetime.now().isoformat())[:7]


def months() -> list[str]:
    """Archive months that exist, newest first."""
    d = Path(store().data_dir)
    return sorted((p.stem for p in d.glob("archive_????-??.enc")), reverse=True)


def files_in(text: str) -> list[str]:
    return list(dict.fromkeys(FILE_RE.findall(text or "")))


def archive(run: dict) -> None:
    """Keep a finished run forever (replacing an earlier copy of the same run)."""
    if run.get("status") not in FINAL:
        return
    entry = {k: run.get(k) for k in ("id", "agent", "kind", "task_id", "started", "finished", "status", "model", "tainted",
                                     "error", "report", "steps", "outbox", "title")}
    entry["files"] = files_in(run.get("report", ""))

    def upd(items):
        for i, r in enumerate(items):
            if r["id"] == entry["id"]:
                items[i] = entry
                return
        items.append(entry)

    store().update(_month(run.get("started", "")), upd, [])


def migrate() -> None:
    """Once: copy runs recorded before the archive existed into it, so older reports stay findable."""
    if store().get("archive_migrated_v2"):
        return
    old = store().get("team_runs", []) or []
    for r in old:
        archive(r)
    by_agent: dict[str, list] = {}
    for r in old:  # and give each teammate's chat its history so far
        if r.get("status") in ("ok", "error", "timeout", "needs_setup"):
            by_agent.setdefault(r["agent"], []).append(
                {"id": uuid.uuid4().hex[:10], "role": "agent", "text": (r.get("report") or r.get("error") or "")[:20000],
                 "ts": r.get("finished") or r.get("started"), "run_id": r["id"], "status": r["status"], "kind": r.get("kind"),
                 "tainted": bool(r.get("tainted")), "outbox": r.get("outbox") or [], "files": files_in(r.get("report", ""))})
    for agent, msgs in by_agent.items():
        try:
            key = _tkey(agent)
        except ValueError:
            continue
        if not store().get(key):
            store().put(key, sorted(msgs, key=lambda m: m["ts"] or "")[-THREAD_MAX:])
    store().put("mate_seen", {a: datetime.now().isoformat(timespec="seconds") for a in by_agent})
    store().put("archive_migrated_v2", True)


def _iter(agent: str = "", status: str = "", since: str = "", before: str = ""):
    migrate()
    for m in months():
        if since and m < _month(since):
            break
        if before and m > _month(before):
            continue
        for r in reversed(store().get(m, []) or []):
            if agent and r.get("agent") != agent:
                continue
            if status and r.get("status") != status:
                continue
            if since and r.get("started", "") < since:
                continue
            if before and r.get("started", "") >= before:
                continue
            yield r


def _titles() -> dict:
    from .team import roster

    try:
        return {a["id"]: a["title"] for a in roster()}
    except Exception:
        return {}


def _words(q: str) -> list[str]:
    return [w for w in re.findall(r"[\w@#.\-]+", (q or "").lower()) if len(w) > 1]


def search(query: str = "", agent: str = "", status: str = "", days: int = 0, before: str = "", limit: int = 20) -> list[dict]:
    """Newest-first runs matching every word of `query` (in the report, the agent's name, its files or the date)."""
    words = _words(query)
    pats = [re.compile(r"(?<!\w)" + re.escape(w)) for w in words]  # word starts: "lisb" finds Lisbon, "7" not 37
    since = (datetime.now() - timedelta(days=days)).isoformat() if days else ""
    titles = _titles()
    out = []
    for r in _iter(agent, status, since, before):
        if words:
            hay = " ".join([r.get("report") or "", r.get("error") or "", r.get("agent", ""), titles.get(r.get("agent"), ""),
                            " ".join(r.get("files") or []), (r.get("started") or "")[:10],
                            datetime.fromisoformat(r["started"]).strftime("%A %d %B %Y") if r.get("started") else ""]).lower()
            hits = [len(p.findall(hay)) for p in pats]
            if not all(hits):
                continue
            r = {**r, "_score": sum(min(h, 5) for h in hits)}
        out.append(r)
        if len(out) >= (limit * 5 if words else limit):
            break
    if words:  # best matches first, newest first among equals
        out.sort(key=lambda r: (r["_score"], r.get("started", "")), reverse=True)
    return out[:limit]


def get(run_id: str) -> dict | None:
    for r in store().get("team_runs", []) or []:
        if r.get("id") == run_id and r.get("status") not in FINAL:
            return r
    for r in _iter():
        if r.get("id") == run_id:
            return r
    return None


def page(agent: str = "", status: str = "", query: str = "", before: str = "", limit: int = 30) -> dict:
    """For the Activity list: one page of runs, newest first, and the cursor for the next page."""
    limit = max(1, min(limit, 100))
    items = search(query, agent, status, before=before, limit=limit + 1) if query else \
        list(_take(_iter(agent, status, before=before), limit + 1))
    more = len(items) > limit
    items = items[:limit]
    return {"items": items, "next": items[-1]["started"] if more and items else None}


def _take(it, n):
    for i, x in enumerate(it):
        if i >= n:
            break
        yield x


def day_counts(days: int = 14) -> list[dict]:
    """Runs per day for the Activity summary: day, total, failed, by agent."""
    since = (datetime.now() - timedelta(days=days)).date().isoformat()
    out: dict[str, dict] = {}
    for r in _iter(since=since):
        d = (r.get("started") or "")[:10]
        e = out.setdefault(d, {"day": d, "total": 0, "failed": 0, "agents": {}})
        e["total"] += 1
        e["failed"] += r.get("status") in ("error", "timeout")
        e["agents"][r["agent"]] = e["agents"].get(r["agent"], 0) + 1
    return sorted(out.values(), key=lambda e: e["day"], reverse=True)


# --------------------------------------------------------------------------- teammate threads

def _tkey(agent: str) -> str:
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", agent or ""):
        raise ValueError("bad agent id")
    return f"thread_{agent}"


def thread(agent: str, limit: int = 80, before: str = "") -> list[dict]:
    migrate()
    items = store().get(_tkey(agent), []) or []
    if before:
        items = [m for m in items if m["ts"] < before]
    return items[-limit:]


def post(agent: str, role: str, text: str, **extra) -> dict:
    msg = {"id": uuid.uuid4().hex[:10], "role": role, "text": text[:20000], "ts": datetime.now().isoformat(timespec="seconds"), **extra}

    def upd(items):
        items.append(msg)
        del items[:-THREAD_MAX]

    store().update(_tkey(agent), upd, [])
    return msg


def mark_read(agent: str) -> None:
    def upd(seen):
        seen[agent] = datetime.now().isoformat(timespec="seconds")

    store().update("mate_seen", upd, {})


def unread() -> dict:
    """{agent: count of the teammate's messages since you last opened its thread}."""
    seen = store().get("mate_seen", {}) or {}
    out = {}
    for p in Path(store().data_dir).glob("thread_*.enc"):
        agent = p.stem.removeprefix("thread_")
        n = sum(1 for m in (store().get(p.stem, []) or []) if m["role"] == "agent" and m["ts"] > seen.get(agent, ""))
        if n:
            out[agent] = n
    return out


def context(agent: str, n: int = 8) -> str:
    """The recent conversation with a teammate, for its next run. The teammate's own words are fenced as data."""
    msgs = thread(agent, n)
    if not msgs:
        return ""
    lines = []
    for m in msgs:
        when = m["ts"][5:16].replace("T", " ")
        if m["role"] == "owner":
            lines.append(f"[{when}] Owner: {m['text'][:1500]}")
        else:
            body = m["text"][:1500]
            if m.get("tainted"):
                body = security.wrap_untrusted(body, "your earlier report (written after reading outside content)")
            lines.append(f"[{when}] You: {body}")
    return "Your conversation with the owner so far (oldest first):\n" + "\n".join(lines)


# --------------------------------------------------------------------------- skills

def _fmt(r: dict, titles: dict, chars: int = 500) -> str:
    when = (r.get("started") or "")[:16].replace("T", " ")
    files = r.get("files") or []
    body = re.sub(r"\s+", " ", r.get("report") or r.get("error") or "").strip()
    return (f"- report {r['id']} · {titles.get(r['agent'], r['agent'])} · {when} · {r.get('status')}"
            + (f"\n  files: {', '.join(f'/api/files/{f}' for f in files)}" if files else "")
            + f"\n  {body[:chars]}{'…' if len(body) > chars else ''}")


@skill
def find_report(query: str = "", agent: str = "", days: int = 0, limit: int = 10) -> str:
    """Search every report the team has ever written (kept forever), newest first. Finds reports by any words in
    them, the teammate, the date (e.g. "2026-10-14" or "Tuesday") or the file they produced. Read one in full with
    read_report.

    Args:
        query: words to look for, e.g. "Lisbon hotel pdf"
        agent: only this teammate's reports (its id, e.g. "research")
        days: only the last N days (0 = all time)
        limit: maximum results (max 30)
    """
    found = search(query, agent, days=max(0, int(days or 0)), limit=max(1, min(int(limit or 10), 30)))
    found = [r for r in found if r.get("status") in ("ok", "error", "timeout", "limited")]
    if not found:
        return "No matching reports." + (" Try fewer or different words." if query else "")
    titles = _titles()
    return f"{len(found)} report(s):\n" + "\n".join(_fmt(r, titles) for r in found)


@skill
def read_report(report_id: str) -> str:
    """Read one team report in full, with the steps it took and the files it made.

    Args:
        report_id: the id shown by find_report, e.g. "3f2a9c1b7d4e"
    """
    r = get(str(report_id).strip())
    if not r:
        return "No report with that id."
    titles = _titles()
    steps = ", ".join(s["name"] for s in r.get("steps") or []) or "none"
    files = r.get("files") or files_in(r.get("report", ""))
    return (f"Report {r['id']} by {titles.get(r['agent'], r['agent'])}, {r.get('started', '')[:16].replace('T', ' ')}, "
            f"status {r.get('status')}\nSteps: {steps}\n" + (f"Files: {', '.join(f'/api/files/{f}' for f in files)}\n" if files else "")
            + f"\n{(r.get('report') or r.get('error') or '(empty)')[:30000]}")


@skill
def find_files(query: str = "") -> str:
    """Find documents the team made for the owner (PDFs, markdown, CSVs) in the output folder, newest first.

    Args:
        query: words in the file name or its text, e.g. "market report"
    """
    from .documents import output_dir

    words = _words(query)
    rows = []
    for p in sorted(output_dir().glob("*"), key=lambda p: p.stat().st_mtime, reverse=True):
        if not p.is_file() or p.name.startswith("."):
            continue
        hay = p.name.lower()
        if words and p.suffix in (".md", ".txt", ".csv"):
            try:
                hay += " " + p.read_text(errors="replace")[:200000].lower()
            except OSError:
                pass
        elif words and p.suffix == ".pdf" and p.with_suffix(".md").exists():
            hay += " " + p.with_suffix(".md").read_text(errors="replace")[:200000].lower()
        if all(w in hay for w in words):
            when = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            rows.append(f"- {p.name} · {when} · {p.stat().st_size // 1024} KB · /api/files/{p.name}")
        if len(rows) >= 30:
            break
    return "\n".join(rows) if rows else "No matching files."
