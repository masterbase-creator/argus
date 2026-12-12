"""Time awareness: a daily (and weekly) briefing, meeting prep from the graph, and goal deadlines.

Every morning at the time you choose, Argus puts together what matters today:

* your calendar (from the private iCal link in Connections), with **meeting prep** for each meeting: the people and
  companies it involves from the graph, what the evidence says about them, recent reports that mention them, CRM
  leads and open goals;
* what **needs you** (drafts and questions in Approvals, goals blocked on you);
* **goals**: in progress, waiting (and on what), and deadlines that are close or missed, against how much free time
  your calendar leaves;
* **hot alerts** from your watches and **conflicting facts**;
* what the team did since yesterday. On your weekly day it adds the week: runs, how many drafts you approved, model
  spend and finished goals.

The briefing is built without a model (your data stays where it is); a short summary paragraph is added by a local
or private-routed model when one is available. Calendar text and anything from the web are untrusted when agents read
the briefing through the `briefing` and `meeting_prep` tools.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from . import business, security, skills
from .skills import skill

KEEP = 30
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WORK_HOURS = (9, 18)
DEFAULTS = {"enabled": True, "time": "08:00", "weekly_day": "mon", "notify": True, "summary": True}
SUMMARY_PROMPT = """Write a 2-3 sentence morning summary for the owner from this briefing: the most important thing to
do today first, then anything at risk (deadlines, blocked goals). Plain, friendly, no lists, no greeting.
{briefing}"""


def _now() -> datetime:
    return datetime.now()


def settings() -> dict:
    return {**DEFAULTS, **(skills.store().get("briefing_settings", {}) or {})}


def save_settings(patch: dict) -> dict:
    cur = settings()
    if "time" in patch:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(patch["time"])):
            raise ValueError("time must look like 08:00")
        cur["time"] = patch["time"]
    if "weekly_day" in patch:
        if patch["weekly_day"] not in DAYS + [""]:
            raise ValueError("weekly_day must be mon..sun or empty")
        cur["weekly_day"] = patch["weekly_day"]
    for k in ("enabled", "notify", "summary"):
        if k in patch:
            cur[k] = bool(patch[k])
    skills.store().put("briefing_settings", cur)
    return cur


# --------------------------------------------------------------------------- calendar

def calendar_ready() -> bool:
    try:
        from . import connectors

        return connectors.ready("calendar")
    except Exception:
        return False


def events(start: datetime, end: datetime) -> list[dict]:
    """Calendar events between two local times (empty when no calendar is connected)."""
    if not calendar_ready():
        return []
    from . import connectors

    tz = connectors._tz()
    out = []
    for e in connectors._events(start.astimezone(tz), end.astimezone(tz)):
        s, en = e["start"], e["end"]
        out.append({"title": e["title"], "where": e["where"], "all_day": e["all_day"], "busy": e["busy"],
                    "start": s.isoformat() if e["all_day"] else s.isoformat(timespec="minutes"),
                    "end": en.isoformat() if e["all_day"] else en.isoformat(timespec="minutes"),
                    "time": "all day" if e["all_day"] else f"{s.strftime('%H:%M')}-{en.strftime('%H:%M')}"})
    return out


def free_hours(evs: list[dict]) -> float:
    """Hours left in today's working day (9-18) after busy, timed events."""
    busy = 0.0
    for e in evs:
        if e["all_day"] or not e["busy"]:
            continue
        s, en = datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"])
        lo = s.replace(hour=WORK_HOURS[0], minute=0)
        hi = s.replace(hour=WORK_HOURS[1], minute=0)
        busy += max(0.0, (min(en, hi) - max(s, lo)).total_seconds() / 3600)
    return round(max(0.0, WORK_HOURS[1] - WORK_HOURS[0] - busy), 1)


# --------------------------------------------------------------------------- meeting prep

def _names_in(text: str) -> list[dict]:
    """Graph entities a meeting is about: names (or aliases) in its title or place, then a looser search."""
    from . import graph

    g = graph.load()
    low = f" {graph.norm(text)} "
    hits = []
    for n in g["nodes"].values():
        if n["id"] == graph.ME or n["type"] not in ("person", "company", "project", "organization", "place"):
            continue
        for name in [n["name"], *(n.get("aliases") or [])]:
            nn = graph.norm(name)
            if len(nn) > 2 and f" {nn} " in low:
                hits.append(n)
                break
    if not hits:  # capitalised words in the title ("Call with Priya")
        for w in re.findall(r"\b[A-Z][a-zA-Z]{2,}\b", text):
            if w.lower() in ("call", "meeting", "sync", "with", "and", "the", "weekly", "daily", "lunch", "review"):
                continue
            for r in graph.search(w, limit=2, g=g):
                n = g["nodes"].get(r["id"])
                if n and n["id"] != graph.ME and n not in hits:
                    hits.append(n)
    return hits[:4]


def prep(event: dict) -> dict:
    """What you should know before a meeting, from your own data."""
    from . import evidence, goals, graph, reports

    text = f"{event.get('title', '')} {event.get('where', '')}"
    people = []
    for n in _names_in(text):
        about = graph.about(n["id"]) or {}
        rels = [f"{r['rel']} {r['other_name']}" if r["dir"] == "out" else f"{r['other_name']} {r['rel']}"
                for r in (about.get("relations") or [])[:5]]
        facts = [f"{c['attribute'].replace('_', ' ')}: {c['value']} ({round(c['confidence'] * 100)}%"
                 + (", disputed" if c["status"] == "conflict" else "") + ")"
                 for c in evidence.for_subject(n["id"])[:4]]
        recent = [{"id": r["id"], "agent": r.get("agent"), "date": (r.get("started") or "")[:10],
                   "excerpt": re.sub(r"\s+", " ", (r.get("report") or ""))[:200]}
                  for r in reports.search(n["name"], limit=2)]
        people.append({"id": n["id"], "name": n["name"], "type": n["type"], "props": n.get("props") or {},
                       "relations": rels, "facts": facts, "reports": recent})
    names = {p["name"].lower() for p in people}
    related = names | {r.get("other_name", "").lower() for n in people
                       for r in ((graph.about(n["id"]) or {}).get("relations") or [])[:8]
                       if r.get("other_type") in ("person", "company", "project", "organization")}
    related = {x for x in related if len(x) > 2}
    words = {w for w in re.findall(r"[a-z]{4,}", text.lower())} - {"call", "meeting", "with", "sync", "weekly"}
    leads = [{"id": x["id"], "name": x.get("name") or x.get("company"), "status": x.get("status"),
              "next_step": x.get("next_step", "")}
             for x in business.leads()
             if related & {str(x.get("name", "")).lower(), str(x.get("company", "")).lower()}][:3]
    open_goals = [{"id": g["id"], "title": g["title"]} for g in goals.goals(include_closed=False)
                  if any(x in g["text"].lower() for x in related)
                  or len(words & set(re.findall(r"[a-z]{4,}", g["text"].lower()))) >= 2][:3]
    return {"event": event, "people": people, "leads": leads, "goals": open_goals}


# --------------------------------------------------------------------------- the briefing

def _needs_you() -> dict:
    from . import goals

    pending = [i for i in business.outbox() if i["status"] == "pending"]
    return {"approvals": len(pending),
            "top": [{"id": i["id"], "kind": i["kind"], "title": i["title"], "agent": i["agent"]} for i in pending[-5:][::-1]],
            "questions": sum(1 for i in pending if i["kind"] == "question"),
            "goals": [{"id": g["id"], "title": g["title"], "why": (g.get("blocked") or "")[:200]}
                      for g in goals.goals(include_closed=False) if g["status"] == "needs_you"]}


def _goals(today: date, free: float | None) -> dict:
    from . import goals

    act, wait, due = [], [], []
    for g in goals.goals(include_closed=False):
        v = goals.view(g["id"]) or g
        row = {"id": g["id"], "title": g["title"], "status": g["status"],
               "progress": v.get("progress"), "deadline": g.get("deadline")}
        if g["status"] == "waiting":
            s = next((x for x in g["steps"] if x["status"] == "waiting"), None)
            row["waiting_on"] = (s or {}).get("wait") or {}
            wait.append(row)
        elif g["status"] in ("active", "planning"):
            act.append(row)
        if g.get("deadline"):
            days = (date.fromisoformat(g["deadline"]) - today).days
            if days <= 7:
                p = v.get("progress") or {"done": 0, "total": 0}
                left = max(0, p["total"] - p["done"])
                risk = days < 0 or (left and days <= 1) or (left > max(1, days) * 2)
                due.append({**row, "days": days, "steps_left": left, "at_risk": bool(risk),
                            "note": ("overdue" if days < 0 else "due today" if days == 0 else f"due in {days} day"
                                     + ("s" if days != 1 else "")) + (f", {left} step{'s' if left != 1 else ''} left" if left else "")
                            + (f"; {free} free hours today" if free is not None and days <= 1 and left else "")})
    return {"active": act, "waiting": wait, "due": sorted(due, key=lambda d: d["days"])}


def _alerts() -> list[dict]:
    from . import watches

    return [{"id": a["id"], "title": a.get("title", "")[:160], "score": a.get("score"), "watch": a.get("watch")}
            for a in watches.alerts("new", 50) if (a.get("score") or 0) >= 50][:5]


def _team(since: datetime) -> dict:
    from . import reports

    rows = list(reports.search(days=max(1, (datetime.now() - since).days or 1), limit=200))
    rows = [r for r in rows if (r.get("started") or "") >= since.isoformat(timespec="seconds")]
    return {"runs": len(rows), "ok": sum(1 for r in rows if r.get("status") == "ok"),
            "failed": sum(1 for r in rows if r.get("status") not in ("ok", "running")),
            "agents": sorted({r.get("agent") for r in rows if r.get("agent")})}


def _week() -> dict:
    from . import goals, learning, router

    week_ago = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")
    outs = [o for o in learning.outcomes(limit=500) if o["ts"] >= week_ago]
    done = [g for g in goals.goals() if g["status"] == "done" and g.get("updated", "") >= week_ago]
    use = router.summary(7)
    return {"decisions": len(outs), "approved": sum(1 for o in outs if o["outcome"] == "approved"),
            "edited": sum(1 for o in outs if o["outcome"] == "edited"),
            "rejected": sum(1 for o in outs if o["outcome"] == "rejected"),
            "goals_done": [{"id": g["id"], "title": g["title"]} for g in done],
            "spend": round(use["total"]["cost"], 2), "calls": use["total"]["n"]}


def build(kind: str = "daily", now: datetime | None = None, summary: bool | None = None) -> dict:
    """Put a briefing together now. kind: daily or weekly."""
    from . import evidence

    now = now or _now()
    today = now.date()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cal_error = ""
    try:
        evs = events(start.astimezone(), (start + timedelta(days=1)).astimezone())
    except Exception as e:
        evs, cal_error = [], security.redact(str(e))[:200]
    try:
        tomorrow = events((start + timedelta(days=1)).astimezone(), (start + timedelta(days=2)).astimezone())
    except Exception:
        tomorrow = []
    free = free_hours(evs) if calendar_ready() and not cal_error else None
    meetings = []
    for e in evs:
        if e["all_day"]:
            meetings.append({"event": e, "people": [], "leads": [], "goals": []})
            continue
        try:
            meetings.append(prep(e))
        except Exception:
            meetings.append({"event": e, "people": [], "leads": [], "goals": []})
    b = {"kind": kind, "date": today.isoformat(), "created": now.isoformat(timespec="seconds"),
         "calendar": {"connected": calendar_ready(), "error": cal_error, "meetings": meetings, "free_hours": free,
                      "tomorrow": [{"time": e["time"], "title": e["title"]} for e in tomorrow[:6]]},
         "needs_you": _needs_you(), "goals": _goals(today, free), "alerts": _alerts(),
         "conflicts": [c["text"] for c in evidence.conflicts()[:5]],
         "team": _team(now - timedelta(days=1))}
    if kind == "weekly":
        b["week"] = _week()
    b["markdown"] = markdown(b)
    b["summary"] = ""
    if settings()["summary"] if summary is None else summary:
        try:
            raw = skills.helper_llm(SUMMARY_PROMPT.format(briefing=security.wrap_untrusted(b["markdown"][:5000], "the briefing")),
                                    kind="summarize", max_tokens=200, private=True)
            b["summary"] = business._clean(raw or "", 600)
        except Exception:
            pass
    return b


def markdown(b: dict) -> str:
    d = date.fromisoformat(b["date"])
    out = [f"## {'Weekly' if b['kind'] == 'weekly' else 'Daily'} briefing, {d.strftime('%A %d %B')}"]
    cal = b["calendar"]
    if cal["connected"]:
        out.append("\n### Today" + (f" ({cal['free_hours']} free hours)" if cal["free_hours"] is not None else ""))
        if cal["error"]:
            out.append(f"- Calendar unavailable: {cal['error']}")
        for m in cal["meetings"]:
            e = m["event"]
            out.append(f"- **{e['time']}** {e['title']}" + (f" @ {e['where']}" if e["where"] else ""))
            for p in m["people"]:
                bits = p["relations"][:3] + p["facts"][:2]
                out.append(f"  - {p['name']} ({p['type']})" + (": " + "; ".join(bits) if bits else ""))
            for lead in m["leads"]:
                out.append(f"  - CRM: {lead['name']} is {lead['status']}" + (f", next: {lead['next_step']}" if lead["next_step"] else ""))
            for g in m["goals"]:
                out.append(f"  - Related goal #{g['id']}: {g['title']}")
        if not cal["meetings"]:
            out.append("- No meetings.")
        if cal["tomorrow"]:
            out.append("- Tomorrow: " + "; ".join(f"{e['time']} {e['title']}" for e in cal["tomorrow"]))
    n = b["needs_you"]
    if n["approvals"] or n["goals"]:
        out.append("\n### Needs you")
        if n["approvals"]:
            out.append(f"- {n['approvals']} item{'s' if n['approvals'] != 1 else ''} in Approvals"
                       + (f" ({n['questions']} question{'s' if n['questions'] != 1 else ''})" if n["questions"] else "")
                       + ": " + "; ".join(i["title"] for i in n["top"][:3]))
        for g in n["goals"]:
            out.append(f"- Goal #{g['id']} {g['title']} is blocked" + (f": {g['why']}" if g["why"] else ""))
    gs = b["goals"]
    if gs["due"] or gs["active"] or gs["waiting"]:
        out.append("\n### Goals")
        for g in gs["due"]:
            out.append(f"- {'⚠️ ' if g['at_risk'] else ''}#{g['id']} {g['title']}: {g['note']}")
        shown = {g["id"] for g in gs["due"]}
        for g in gs["active"]:
            if g["id"] in shown:
                continue
            p = g.get("progress") or {}
            out.append(f"- #{g['id']} {g['title']}: {p.get('done', 0)}/{p.get('total', 0)} steps")
        for g in gs["waiting"]:
            w = g.get("waiting_on") or {}
            on = (f"a reply from {w['email_from']}" if w.get("email_from") else f"{w['hours']} hours" if w.get("hours")
                  else "your approvals" if w.get("approvals") else "something")
            out.append(f"- #{g['id']} {g['title']}: waiting for {on}")
    if b["alerts"]:
        out.append("\n### Hot alerts")
        out += [f"- ({a['score']}) {a['title']}" for a in b["alerts"]]
    if b["conflicts"]:
        out.append("\n### Facts that disagree")
        out += [f"- {c}" for c in b["conflicts"]]
    t = b["team"]
    out.append(f"\n### Team since yesterday\n- {t['runs']} runs ({t['ok']} finished, {t['failed']} failed)"
               + (f" by {', '.join(t['agents'][:6])}" if t["agents"] else ""))
    if b.get("week"):
        w = b["week"]
        out.append(f"\n### This week\n- You decided on {w['decisions']} drafts: {w['approved']} approved, {w['edited']} "
                   f"edited, {w['rejected']} rejected.\n- {w['calls']} model calls, ${w['spend']} spent."
                   + (f"\n- Finished goals: {', '.join(g['title'] for g in w['goals_done'])}" if w["goals_done"] else ""))
    return "\n".join(out)


# --------------------------------------------------------------------------- history and schedule

def history(limit: int = KEEP) -> list[dict]:
    return list(reversed((skills.store().get("briefings", {}) or {}).get("items", [])))[:limit]


def latest() -> dict | None:
    h = history(1)
    return h[0] if h else None


def save(b: dict) -> dict:
    def add(d):
        items = [x for x in d.setdefault("items", []) if not (x["date"] == b["date"] and x["kind"] == b["kind"])]
        items.append(b)
        d["items"] = items[-KEEP:]

    skills.store().update("briefings", add, {})
    return b


def due(now: datetime | None = None) -> str | None:
    """The kind of briefing that is due now (daily/weekly), or None."""
    st = settings()
    if not st["enabled"]:
        return None
    now = now or _now()
    hh, mm = map(int, st["time"].split(":"))
    if now < now.replace(hour=hh, minute=mm, second=0, microsecond=0):
        return None
    last = (skills.store().get("briefings", {}) or {}).get("last") or ""
    if last == now.date().isoformat():
        return None
    return "weekly" if st["weekly_day"] and DAYS[now.weekday()] == st["weekly_day"] else "daily"


def tick(now: datetime | None = None) -> dict | None:
    """Run by the team daemon: build, save and announce today's briefing once, at your time."""
    now = now or _now()
    kind = due(now)
    if not kind:
        return None

    def mark(d):
        d["last"] = now.date().isoformat()

    skills.store().update("briefings", mark, {})
    b = save(build(kind, now))
    if settings()["notify"]:
        n, gs = b["needs_you"], b["goals"]
        bits = [f"{len(b['calendar']['meetings'])} meetings" if b["calendar"]["connected"] else "",
                f"{n['approvals']} approvals" if n["approvals"] else "",
                f"{sum(1 for g in gs['due'] if g['at_risk'])} goals at risk" if any(g["at_risk"] for g in gs["due"]) else "",
                f"{len(b['alerts'])} hot alerts" if b["alerts"] else ""]
        from .team import notify

        notify(f"Your {kind} briefing: " + (", ".join(x for x in bits if x) or "a quiet day") + ".")
    return b


# --------------------------------------------------------------------------- tools

@skill
def briefing(kind: str = "daily") -> str:
    """Today's briefing for the owner: calendar with meeting prep, what needs them, goals and deadlines, hot alerts,
    conflicting facts and what the team did. Use for "what's on today?", "what should I focus on?".

    Args:
        kind: daily or weekly (weekly adds the week's numbers)
    """
    b = build("weekly" if kind == "weekly" else "daily", summary=False)
    return security.wrap_untrusted(b["markdown"], "the briefing (calendar, alerts and reports can contain outside text)")


@skill
def meeting_prep(meeting: str = "") -> str:
    """Prepare for a meeting: who it involves (from the graph), what's known about them, recent reports, CRM leads and
    related goals. Without `meeting`, the next meeting on the calendar today or tomorrow.

    Args:
        meeting: words from the meeting's title, or a name ("Priya", "Studio Nord")
    """
    now = _now()
    try:
        evs = events(now.astimezone(), (now + timedelta(days=2)).astimezone())
    except Exception as e:
        evs = []
        if not meeting:
            return f"Calendar unavailable: {security.redact(str(e))[:200]}"
    timed = [e for e in evs if not e["all_day"]]
    if meeting:
        q = meeting.lower()
        ev = next((e for e in timed if q in e["title"].lower()), None) or {"title": meeting, "where": "", "time": "",
                                                                            "all_day": False}
    else:
        if not timed:
            return "No meetings today or tomorrow." if calendar_ready() else "No calendar connected (Team > Company > Connections)."
        ev = timed[0]
    p = prep(ev)
    lines = [f"Meeting: {ev.get('time', '')} {ev['title']}".strip()]
    for x in p["people"]:
        lines.append(f"\n{x['name']} ({x['type']})" + (": " + ", ".join(f"{k}: {v}" for k, v in x["props"].items() if k != "is_me") if x["props"] else ""))
        lines += [f"- {r}" for r in x["relations"]] + [f"- {f}" for f in x["facts"]]
        lines += [f"- Report {r['date']} by {r['agent']}: {r['excerpt']}" for r in x["reports"]]
    lines += [f"- CRM lead {lead['name']}: {lead['status']}" + (f", next: {lead['next_step']}" if lead["next_step"] else "") for lead in p["leads"]]
    lines += [f"- Related goal #{g['id']}: {g['title']}" for g in p["goals"]]
    if len(lines) == 1:
        lines.append("Nothing about this meeting in the graph, CRM or goals yet.")
    return security.wrap_untrusted("\n".join(lines), "meeting prep (calendar and reports can contain outside text)")
