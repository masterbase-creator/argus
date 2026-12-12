"""Persistent Autonomous Execution Engine: goals that run for days and survive restarts.

A goal is an objective broken into steps. Each step goes to a teammate as an ordinary team task; when it finishes,
its result is added to the goal's checkpoint (what's been done and learnt so far) and the next step starts. Everything
is saved after every change, so a crash, a reboot or a usage limit only pauses a goal: the daemon (or `argus team
drain`) picks it up at the next step. Tasks interrupted by a usage limit already resume mid-run (team.py).

On top of that:
- budgets per goal: runs, hours and model spend (metered by the router);
- waiting steps: "wait 2 days", "wait until Priya replies" (an email from an address), "wait for my approvals";
- review (D): another teammate checks each step before it counts; drafts the step made stay out of Approvals until
  the reviewer passes them, and are withdrawn if it sends the step back;
- goal teams (D): a temporary team designed for the goal, retired when the goal ends.

Nothing here can send or publish: steps run as team tasks with the same tools, policy and Approvals as any run.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta

from . import business, reports, security, skills

STATUSES = ("planning", "active", "waiting", "needs_you", "paused", "done", "failed", "cancelled")
OPEN = ("planning", "active", "waiting", "needs_you", "paused")
STEP_STATUSES = ("todo", "queued", "running", "review", "waiting", "done", "failed", "skipped")
DEFAULT_BUDGET = {"max_runs": 30, "max_hours": 72, "max_cost": 0.0}  # 0 = no spend limit
MAX_STEPS = 12
MAX_ATTEMPTS = 2
MAX_REVISIONS = 1
STALE_MINUTES = 30  # a step's task still "running" this long after its run limit: the process died, so run it again
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

PLAN_PROMPT = """Break this goal into a short plan of concrete steps for an AI team. Reply with JSON only, no prose:
{{"title": "short goal title (max 8 words)",
  "steps": [{{"text": "what to do in this step, specific and self-contained", "agent": "teammate id"}},
            {{"text": "Wait for a reply from x@example.com", "wait": {{"email_from": "x@example.com"}}}},
            {{"text": "Wait 2 days", "wait": {{"hours": 48}}}}]}}

Rules:
- 2 to {max_steps} steps. Each step is one teammate's job that ends in a report. Use wait steps only when the goal
  really needs to wait for time to pass or for someone's email reply.
- Steps can't send or publish anything themselves: drafts go to the owner's Approvals. Plan for that ("draft the
  email to ...").
- Pick each step's agent from this list (id: role):
{agents}

The goal:
{goal}
"""

STEP_PROMPT = """You are working on one step of a longer goal (goal #{gid}: {title}).

The goal: {text}

The plan:
{plan}

{checkpoint}Your step (step {n} of {total}): {step}
{feedback}
Do this step only, then report what you did and found, with sources. The next steps build on your report."""

REVIEW_PROMPT = """Review a teammate's work on one step of a goal (goal #{gid}: {title}).

The goal: {text}
The step: {step}

{report}

Check it like a careful colleague: is the step actually done, are the facts sourced and plausible, are drafts
accurate, polite and safe to send? Reply with APPROVE or REVISE on the first line, then at most 120 words: what's
good, and for REVISE exactly what to fix."""


class GoalError(ValueError):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _all() -> dict:
    return skills.store().get("goals", {}) or {}


def goals(include_closed: bool = True) -> list[dict]:
    items = list(_all().get("items", {}).values())
    if not include_closed:
        items = [g for g in items if g["status"] in OPEN]
    return sorted(items, key=lambda g: (g["status"] not in OPEN, -g["id"]))


def get(gid: int | str) -> dict:
    g = _all().get("items", {}).get(str(gid))
    if not g:
        raise GoalError(f"no goal #{gid}")
    return g


def _update(gid, fn):
    def upd(d):
        g = d.get("items", {}).get(str(gid))
        if not g:
            raise GoalError(f"no goal #{gid}")
        out = fn(g)
        if out is not False:  # False: nothing changed, so the goal keeps its "updated" time
            g["updated"] = _now()
        return out if isinstance(out, bool) else dict(g)

    return skills.store().update("goals", upd, {})


def _log(g: dict, text: str) -> None:
    g.setdefault("log", []).append({"ts": _now(), "text": text[:500]})
    del g["log"][:-200]


# --------------------------------------------------------------------------- creating and planning

def _agents(team_id: str | None = None) -> list[dict]:
    from . import team

    mates = [a for a in team.roster() if a["enabled"] or (team_id and a["team"] == team_id)]
    if team_id:
        own = [a for a in mates if a["team"] == team_id]
        mates = own + [a for a in mates if a["team"] != team_id and a["id"] == "chief"]
    return mates


def clean_deadline(value) -> str | None:
    """A deadline as YYYY-MM-DD (a date or an ISO date-time is accepted), or None."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).strip()[:19].replace(" ", "T")).date().isoformat()
    except ValueError:
        raise GoalError("deadline must be a date like 2027-01-31")


def set_deadline(gid: int, deadline: str | None) -> dict:
    d = clean_deadline(deadline)
    out = _update(gid, lambda g: g.update(deadline=d) or True)
    if not out:
        raise GoalError("no such goal")
    return get(gid)


def deadline_ics(gid: int) -> str:
    """The goal's deadline as an all-day calendar event, for "Add to calendar"."""
    import icalendar

    g = get(gid)
    if not g or not g.get("deadline"):
        raise GoalError("this goal has no deadline")
    day = datetime.fromisoformat(g["deadline"]).date()
    cal = icalendar.Calendar()
    cal.add("prodid", "-//Argus//goals//EN")
    cal.add("version", "2.0")
    ev = icalendar.Event()
    ev.add("uid", f"goal-{gid}@argus")
    ev.add("summary", f"Goal due: {g['title']}")
    ev.add("dtstart", day)
    ev.add("dtend", day + timedelta(days=1))
    ev.add("description", g["text"][:1000])
    cal.add_component(ev)
    return cal.to_ical().decode()


def create(text: str, *, title: str = "", form_team: bool = False, review: bool = False, budget: dict | None = None,
           steps: list[dict] | None = None, by: str = "owner", plan_now: bool = False,
           deadline: str | None = None) -> dict:
    """A new goal. It's planned in the background (or right away with plan_now) unless you give the steps."""
    text = business._clean(text, 4000)
    deadline = clean_deadline(deadline)
    if len(text) < 8:
        raise GoalError("describe the goal in a sentence")
    b = {**DEFAULT_BUDGET}
    for k, v in (budget or {}).items():
        if k in b:
            try:
                b[k] = max(0, float(v)) if k == "max_cost" else max(1, int(v))
            except (TypeError, ValueError):
                raise GoalError(f"budget {k}: not a number")
    ctx = business.ctx()

    def add(d):
        d.setdefault("next", 1)
        items = d.setdefault("items", {})
        if sum(1 for g in items.values() if g["status"] in OPEN) >= 25:
            raise GoalError("25 open goals is the limit; finish or cancel some first")
        gid = d["next"]
        d["next"] += 1
        g = {"id": gid, "title": business._one_line(title, 80) or business._one_line(text, 80), "text": text,
             "status": "planning", "steps": [], "checkpoint": "", "log": [], "budget": b, "used": {"runs": 0},
             "team": None, "temp_team": bool(form_team), "review": bool(review), "by": by,
             "tainted": bool(ctx.get("tainted")) if by != "owner" else False, "created": _now(), "updated": _now(),
             "deadline": deadline}
        _log(g, f"Goal created by {by}.")
        items[str(gid)] = g
        return g

    g = skills.store().update("goals", add, {})
    if steps:
        set_plan(g["id"], steps)
        return get(g["id"])
    if plan_now:
        plan(g["id"])
        return get(g["id"])
    threading.Thread(target=_plan_and_start, args=(g["id"],), daemon=True).start()
    return g


def _plan_and_start(gid: int) -> None:
    try:
        plan(gid)
        tick()
        from . import team

        team.kick()
    except Exception as e:  # the goal shows the problem; nothing else depends on this thread
        why = f"Planning failed: {security.redact(str(e))[:300]}"
        try:
            _update(gid, lambda g: (g.update(status="needs_you", blocked=why), _log(g, "Planning failed.")))
        except GoalError:
            pass


def plan(gid: int) -> dict:
    """Design the goal's team (if asked) and plan its steps with the planning model."""
    from . import team

    g = get(gid)
    team_id = g.get("team")
    if g["temp_team"] and not team_id:
        spec = team.design_team(g["text"])
        made = team.create_team(f"{spec['name']} (goal {gid})", spec["goal"], spec["members"], spec.get("icon", "users"))
        team_id = made["id"]

        def keep(x):
            x["team"] = team_id
            _log(x, f"Formed a team for this goal: {made['name']} ({len(made['members'])} teammates).")

        _update(gid, keep)
        _mark_team(team_id, gid)
    mates = _agents(team_id)
    if not mates:
        raise GoalError("no teammates are enabled; turn some on in Team first")
    agents = "\n".join(f"- {a['id']}: {a['title']} ({a['dept']}). {a['mission'][:160]}" for a in mates[:24])
    raw = skills.helper_llm(PLAN_PROMPT.format(max_steps=MAX_STEPS, agents=agents, goal=g["text"]), kind="plan",
                            max_tokens=1500)
    data = {}
    if raw:
        m = re.search(r"\{.*\}", raw, re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except ValueError:
            data = {}
    steps = data.get("steps") if isinstance(data.get("steps"), list) else None
    if not steps:  # no planning model, or an unusable answer: one step for the best-placed teammate
        lead = next((a for a in mates if a["id"] == "chief"), mates[0])
        steps = [{"text": g["text"], "agent": lead["id"]}]
    if data.get("title") and g["title"] == business._one_line(g["text"], 80):
        _update(gid, lambda x: x.update(title=business._one_line(data["title"], 80)))
    return set_plan(gid, steps)


def _mark_team(team_id: str, gid: int) -> None:
    def upd(t):
        if team_id in t:
            t[team_id]["goal_id"] = gid

    skills.store().update("teams", upd, {})


def _clean_step(s: dict, n: int, ids: set, default_agent: str) -> dict:
    text = business._clean(str(s.get("text") or ""), 2000)
    wait = None
    w = s.get("wait") if isinstance(s.get("wait"), dict) else None
    if w:
        if w.get("email_from") and EMAIL_RE.fullmatch(str(w["email_from"]).strip()):
            wait = {"email_from": str(w["email_from"]).strip().lower()}
        elif w.get("hours"):
            try:
                wait = {"hours": max(0.05, min(24 * 30, float(w["hours"])))}
            except (TypeError, ValueError):
                wait = None
        elif w.get("approvals"):
            wait = {"approvals": True}
    agent = s.get("agent") if s.get("agent") in ids else default_agent
    return {"n": n, "text": text or "Wait", "agent": None if wait else agent, "wait": wait, "status": "todo",
            "attempts": 0, "revisions": 0}


def set_plan(gid: int, steps: list[dict]) -> dict:
    """Replace the steps that haven't started yet (finished steps stay, so re-planning never loses work)."""
    g = get(gid)
    mates = _agents(g.get("team"))
    ids = {a["id"] for a in mates}
    default = next((a["id"] for a in mates if a["team"] == g.get("team")), None) or \
        next((a["id"] for a in mates if a["id"] == "chief"), None) or (mates[0]["id"] if mates else "chief")

    def upd(x):
        kept = [s for s in x["steps"] if s["status"] not in ("todo",)]
        new = [_clean_step(s, len(kept) + i + 1, ids, default) for i, s in enumerate(steps[: MAX_STEPS - len(kept)])
               if isinstance(s, dict) and (s.get("text") or s.get("wait"))]
        if not new and not kept:
            raise GoalError("a plan needs at least one step")
        x["steps"] = kept + new
        if x["status"] == "planning":
            x["status"] = "active"
            x["started"] = _now()
        _log(x, f"Plan: {len(new)} step(s).")

    return _update(gid, upd)


# --------------------------------------------------------------------------- control

def pause(gid: int) -> dict:
    return _update(gid, lambda g: (_require_open(g), g.update(status="paused"), _log(g, "Paused by you.")))


def resume(gid: int) -> dict:
    def upd(g):
        _require_open(g)
        g.update(status="active", blocked="")
        for s in g["steps"]:
            if s["status"] == "failed":
                s.update(status="todo", attempts=0)
        if g["budget"]["max_hours"] and g.get("started"):  # resuming after a budget stop gives it a fresh clock
            g["started"] = _now() if _over_budget(g) else g["started"]
        _log(g, "Resumed.")

    _update(gid, upd)
    tick()
    return get(gid)


def cancel(gid: int) -> dict:
    g = _update(gid, lambda g: (_require_open(g), g.update(status="cancelled", finished=_now()), _log(g, "Cancelled by you.")))
    _cancel_tasks(g)
    _retire(g)
    return get(gid)


def _require_open(g: dict) -> None:
    if g["status"] not in OPEN:
        raise GoalError(f"goal #{g['id']} is {g['status']}")


def set_budget(gid: int, budget: dict) -> dict:
    def upd(g):
        for k, v in budget.items():
            if k in DEFAULT_BUDGET:
                g["budget"][k] = max(0, float(v)) if k == "max_cost" else max(1, int(v))

    return _update(gid, upd)


def skip_step(gid: int, n: int) -> dict:
    def upd(g):
        s = next((s for s in g["steps"] if s["n"] == n), None)
        if not s or s["status"] in ("done", "skipped"):
            raise GoalError("no such open step")
        s.update(status="skipped", finished=_now())
        _log(g, f"Step {n} skipped by you.")
        if g["status"] == "needs_you":
            g.update(status="active", blocked="")

    _update(gid, upd)
    tick()
    return get(gid)


def delete(gid: int) -> None:
    g = get(gid)
    if g["status"] in OPEN:
        cancel(gid)
    skills.store().update("goals", lambda d: d.get("items", {}).pop(str(gid), None), {})


def _cancel_tasks(g: dict) -> None:
    ids = {s.get("task_id") for s in g["steps"]} | {s.get("review_task") for s in g["steps"]}

    def upd(q):
        for t in q.get("items", []):
            if t["id"] in ids and t["status"] == "queued":
                t.update(status="cancelled", finished=_now())

    skills.store().update("team_tasks", upd, {})


def _retire(g: dict) -> None:
    """A goal's own team is retired when the goal ends; its reports stay searchable."""
    if g.get("temp_team") and g.get("team"):
        from . import team

        try:
            team.delete_team(g["team"])
            _update(g["id"], lambda x: _log(x, "The goal's team was retired."))
        except Exception:
            pass


# --------------------------------------------------------------------------- the runner

def _spent(g: dict) -> float:
    from . import router

    return float(router.spend(f"goal:{g['id']}").get("cost") or 0)


def _over_budget(g: dict) -> str:
    b, used = g["budget"], g.get("used", {})
    if b.get("max_runs") and used.get("runs", 0) >= b["max_runs"]:
        return f"it used its budget of {b['max_runs']} runs"
    if b.get("max_hours") and g.get("started"):
        if datetime.now() > datetime.fromisoformat(g["started"]) + timedelta(hours=b["max_hours"]):
            return f"it ran past its {b['max_hours']} hour budget"
    if b.get("max_cost") and _spent(g) >= b["max_cost"]:
        return f"it spent its ${b['max_cost']:.2f} model budget"
    return ""


def _plan_text(g: dict, current: int) -> str:
    mark = {"done": "x", "skipped": "-"}
    return "\n".join(f"[{mark.get(s['status'], '>' if s['n'] == current else ' ')}] {s['n']}. {s['text']}"
                     + (f" ({s['agent']})" if s.get("agent") else "") for s in g["steps"])


def _step_prompt(g: dict, s: dict) -> str:
    cp = g.get("checkpoint", "").strip()
    cp = (security.wrap_untrusted(cp[-8000:], "what the team has done on this goal so far") + "\n\n") if cp else ""
    fb = (f"\nA reviewer sent your earlier attempt back with this feedback; fix it:\n{s['feedback']}\n"
          if s.get("feedback") else "")
    return STEP_PROMPT.format(gid=g["id"], title=g["title"], text=g["text"], plan=_plan_text(g, s["n"]),
                              checkpoint=cp, n=s["n"], total=len(g["steps"]), step=s["text"], feedback=fb)


def _reviewer(g: dict, s: dict) -> str | None:
    mates = [a for a in _agents(g.get("team")) if a["id"] != s.get("agent")]
    pick = next((a for a in mates if a["team"] == g.get("team") and g.get("team")), None) or \
        next((a for a in mates if a["id"] == "chief"), None) or (mates[0] if mates else None)
    return pick["id"] if pick else None


def _queue(agent: str, text: str, g: dict, review: bool) -> int:
    t = business.queue_task(agent, text, source="goal", tainted=bool(g.get("tainted")) or bool(g.get("checkpoint")),
                            extra={"goal": g["id"], "review": review})
    return t["id"]


def _task(task_id) -> dict | None:
    return next((t for t in business.tasks() if t["id"] == task_id), None)


def _stale(t: dict) -> bool:
    from . import team

    if t["status"] != "running" or not t.get("started"):
        return False
    limit = team.settings()["run_timeout"] / 60 + STALE_MINUTES
    return datetime.now() > datetime.fromisoformat(t["started"]) + timedelta(minutes=limit)


def _wait_met(g: dict, s: dict) -> bool:
    w = s.get("wait") or {}
    since = s.get("started") or _now()
    if "hours" in w:
        return datetime.now() >= datetime.fromisoformat(since) + timedelta(hours=w["hours"])
    if w.get("approvals"):
        runs = _goal_runs(g)
        return not any(i["status"] in ("pending", "working", "review") for i in business.outbox() if i.get("run_id") in runs)
    if w.get("email_from"):
        if s.get("checked") and datetime.now() < datetime.fromisoformat(s["checked"]) + timedelta(minutes=10):
            return False
        s["checked"] = _now()
        if not business.mail_ready():
            return False
        try:
            days = max(1, (datetime.now() - datetime.fromisoformat(since)).days + 1)
            mails = business.fetch_mail(limit=30, since_days=days)
        except Exception:
            return False
        hit = next((m for m in mails if w["email_from"] in str(m.get("from", "")).lower()
                    and _mail_time(m) >= datetime.fromisoformat(since)), None)
        if hit:
            s["result"] = f"Reply from {w['email_from']}: {hit.get('subject', '')}"
            return True
    return False


def _mail_time(m: dict) -> datetime:
    from email.utils import parsedate_to_datetime

    try:
        return parsedate_to_datetime(m.get("date", "")).astimezone().replace(tzinfo=None)
    except (TypeError, ValueError):
        return datetime.min


def _goal_runs(g: dict) -> set:
    return {s.get("run_id") for s in g["steps"] if s.get("run_id")} | {r for s in g["steps"] for r in s.get("runs", [])}


def _report(run_id: str | None) -> dict:
    return (reports.get(run_id) if run_id else None) or {}


def _verdict(text: str) -> tuple[bool, str]:
    first = (text or "").strip().splitlines()[0].upper() if (text or "").strip() else ""
    return ("REVISE" not in first[:40]), (text or "").strip()[:1500]


def _complete(g: dict, s: dict, report: str) -> None:
    s.update(status="done", finished=_now(), result=report[:4000])
    g["checkpoint"] = (g.get("checkpoint", "") + f"\n\n## Step {s['n']} ({s.get('agent') or 'wait'}): {s['text']}\n"
                       + report[:1500]).strip()[-20000:]
    _log(g, f"Step {s['n']} done.")


def tick() -> list[int]:
    """Move every open goal one step along. Cheap (no model calls); the daemon calls it every loop."""
    changed = []
    for g in goals(include_closed=False):
        if g["status"] in ("planning", "paused", "needs_you"):
            if g["status"] == "planning" and datetime.now() > datetime.fromisoformat(g["created"]) + timedelta(minutes=15):
                threading.Thread(target=_plan_and_start, args=(g["id"],), daemon=True).start()  # planner died: retry
                _update(g["id"], lambda x: x.update(created=_now()))
            continue
        try:
            for _ in range(6):  # follow a goal through several quick transitions (a wait that's over, the next step)
                if not _advance(g["id"]):
                    break
                if g["id"] not in changed:
                    changed.append(g["id"])
        except GoalError:
            continue
    return changed


def _advance(gid: int) -> bool:
    queue: list[tuple] = []
    release: list[tuple] = []

    def step(g):
        if g["status"] not in ("active", "waiting"):
            return False
        why = _over_budget(g)
        if why:
            g.update(status="needs_you", blocked=f"Paused because {why}. Raise the budget or resume to continue.")
            _log(g, f"Paused: {why}.")
            return True
        s = next((s for s in g["steps"] if s["status"] not in ("done", "skipped")), None)
        if s is None:
            g.update(status="done", finished=_now())
            g["summary"] = (g["steps"][-1].get("result") or "")[:4000] if g["steps"] else ""
            _log(g, "Goal done.")
            return True
        if s["status"] == "todo":
            s["started"] = _now()
            if s.get("wait"):
                s["status"] = "waiting"
                g["status"] = "waiting"
                _log(g, f"Step {s['n']}: waiting ({s['text']}).")
            else:
                queue.append(("step", s["n"], s["agent"], _step_prompt(g, s)))
                s["status"] = "queued"
                g["status"] = "active"
            return True
        if s["status"] == "waiting":
            if _wait_met(g, s):
                g["status"] = "active"
                _complete(g, s, s.get("result") or "The wait is over.")
            return True  # `checked` may have changed
        if s["status"] in ("queued", "running"):
            t = _task(s.get("task_id"))
            if t is None:  # never queued (a crash in between) or long gone: run the step again
                s["status"] = "todo"
                return True
            if t["status"] in ("queued", "running"):
                if _stale(t):
                    business.requeue_task(t["id"])
                    _log(g, f"Step {s['n']}: its run was interrupted; running it again.")
                    return True
                if s["status"] != t["status"]:
                    s["status"] = t["status"]
                    return True
                return False
            run_id = t.get("run_id") or ""
            s["run_id"] = run_id
            s.setdefault("runs", []).append(run_id)
            g["used"]["runs"] = g["used"].get("runs", 0) + 1
            rep = _report(run_id)
            if rep.get("tainted"):
                g["tainted"] = True
            if t["status"] == "done":
                if g.get("review"):
                    rv = _reviewer(g, s)
                    if rv:
                        s.update(status="review", reviewer=rv)
                        queue.append(("review", s["n"], rv, REVIEW_PROMPT.format(
                            gid=g["id"], title=g["title"], text=g["text"], step=s["text"],
                            report=security.wrap_untrusted((rep.get("report") or "")[:8000], f"{s['agent']}'s report"))))
                        _log(g, f"Step {s['n']} done; {rv} is reviewing it.")
                        return True
                _complete(g, s, rep.get("report") or "")
                return True
            s["attempts"] = s.get("attempts", 0) + 1
            if s["attempts"] < MAX_ATTEMPTS:
                s["status"] = "todo"
                _log(g, f"Step {s['n']} didn't finish; trying again.")
            else:
                s["status"] = "failed"
                g.update(status="needs_you", blocked=f"Step {s['n']} failed {s['attempts']} times. "
                         + ((rep.get("error") or rep.get("report") or "")[:300]))
                _log(g, f"Step {s['n']} failed; waiting for you.")
            return True
        if s["status"] == "review":
            t = _task(s.get("review_task"))
            if t is None:  # the review was never queued: pass the step on rather than stall the goal
                release.append(([s.get("run_id")], True, "Released without review"))
                _complete(g, s, _report(s.get("run_id")).get("report") or "")
                return True
            if t["status"] in ("queued", "running"):
                if _stale(t):
                    business.requeue_task(t["id"])
                return False
            g["used"]["runs"] = g["used"].get("runs", 0) + 1
            rep = _report(t.get("run_id"))
            passed, note = _verdict(rep.get("report") or "") if t["status"] == "done" else (True, "")
            run_rep = _report(s.get("run_id")).get("report") or ""
            if passed or s.get("revisions", 0) >= MAX_REVISIONS:
                release.append(([s.get("run_id")], True, f"Reviewed by {s.get('reviewer')}", s.get("agent")))
                _complete(g, s, run_rep + (f"\n\nReview ({s.get('reviewer')}): {note[:600]}" if note else ""))
            else:
                release.append(([s.get("run_id")], False, note[:300], s.get("agent")))
                s.update(status="todo", feedback=note, revisions=s.get("revisions", 0) + 1)
                _log(g, f"Step {s['n']}: {s.get('reviewer')} asked for changes.")
            return True
        return False

    changed = _update(gid, step)
    for runs, ok, note, who in release:
        business.release_held([r for r in runs if r], ok, note)
        if who:
            from . import learning

            learning.record_review(who, ok, note)
    for kind, n, agent, text in queue:
        g = get(gid)
        try:
            tid = _queue(agent, text, g, review=bool(g.get("review")) and kind == "step")
        except business.BusinessError as e:
            why = str(e)
            _update(gid, lambda x, why=why, n=n: (x.update(status="needs_you", blocked=why), _log(x, f"Couldn't queue step {n}.")))
            continue

        def mark(x, tid=tid, n=n, kind=kind):
            s = next(s for s in x["steps"] if s["n"] == n)
            s["review_task" if kind == "review" else "task_id"] = tid

        _update(gid, mark)
    g = get(gid)
    if g["status"] in ("done", "failed", "cancelled") and changed:
        _retire(g)
        try:
            from . import team

            team.notify(f"Goal done: {g['title']}")
        except Exception:
            pass
    return bool(changed)


# --------------------------------------------------------------------------- views

def view(gid: int) -> dict:
    """A goal with what it needs from you (drafts and questions its steps made) and its spend."""
    g = get(gid)
    runs = _goal_runs(g)
    needs = [{"id": i["id"], "kind": i["kind"], "title": i["title"], "status": i["status"]}
             for i in business.outbox() if i.get("run_id") in runs and i["status"] in ("pending", "review")]
    done = sum(1 for s in g["steps"] if s["status"] in ("done", "skipped"))
    nxt = next((s for s in g["steps"] if s["status"] not in ("done", "skipped")), None)
    return {**g, "needs": needs, "progress": {"done": done, "total": len(g["steps"])},
            "next": nxt, "spent": round(_spent(g), 4)}


def board_cards() -> list[dict]:
    """Goal cards for the Board: one per open goal, in the column of what it's doing now."""
    cards = []
    for g in goals(include_closed=True)[-40:]:
        v = view(g["id"])
        col = {"planning": "todo", "active": "working", "waiting": "working", "needs_you": "needs", "paused": "todo",
               "done": "done", "failed": "done", "cancelled": "done"}[g["status"]]
        if v["needs"] and col == "working":
            col = "needs"
        cards.append({"col": col, "kind": "goal", "id": f"goal-{g['id']}", "goal": g["id"], "title": g["title"],
                      "summary": (v["next"] or {}).get("text", "") if v["next"] else (g.get("summary") or "")[:200],
                      "status": g["status"], "when": g.get("updated"), "progress": v["progress"],
                      "agent": "chief", "agent_title": f"Goal #{g['id']}", "icon": "target", "dept": "Goals",
                      "team": g.get("team")})
    return cards


# --------------------------------------------------------------------------- agent tools

@skills.skill
def start_goal(objective: str, steps: str = "", form_team: bool = False, review: bool = False, deadline: str = "") -> str:
    """Start a long-running goal that the team works through step by step, over hours or days, surviving restarts.
    Use for multi-step objectives, not quick questions.

    objective: what should be achieved, in a sentence or two
    steps: optional plan, one step per line ("research: find 20 ...", "sales: draft ..."); empty = plan it for me
    form_team: design a temporary team just for this goal (retired when it's done)
    review: have another teammate check each step before it counts
    deadline: optional due date, YYYY-MM-DD
    """
    c = business.ctx()
    plan_steps = None
    if steps.strip():
        plan_steps = []
        for line in steps.strip().splitlines()[:MAX_STEPS]:
            agent, _, text = line.partition(":") if re.match(r"^\s*[a-z][a-z0-9-]{1,30}\s*:", line) else ("", "", line)
            plan_steps.append({"agent": agent.strip(), "text": text.strip() or line.strip()})
    try:
        g = create(objective, form_team=form_team, review=review, steps=plan_steps, by=c["agent"], deadline=deadline or None)
    except GoalError as e:
        return f"Refused: {e}"
    if plan_steps:
        tick()
        from . import team

        team.kick()
    return (f"Goal #{g['id']} started: {g['title']}. "
            + ("It's being planned now; " if not plan_steps else f"{len(plan_steps)} steps; ")
            + "the team works on it in the background. Progress is on the Goals page.")


@skills.skill
def goal_status(goal_id: int = 0) -> str:
    """Progress of the owner's goals: the plan, what's done, what's next, and what's waiting for the owner.

    goal_id: one goal's number; 0 = a summary of all open goals
    """
    if goal_id:
        try:
            v = view(goal_id)
        except GoalError as e:
            return str(e)
        lines = [f"Goal #{v['id']}: {v['title']} [{v['status']}] {v['progress']['done']}/{v['progress']['total']} steps",
                 v["text"], ""]
        lines += [f"- {s['n']}. [{s['status']}] {s['text']}" + (f" ({s['agent']})" if s.get("agent") else "")
                  for s in v["steps"]]
        if v.get("blocked"):
            lines.append(f"\nBlocked: {v['blocked']}")
        if v["needs"]:
            lines.append(f"\nWaiting for the owner: {len(v['needs'])} item(s) in Approvals.")
        if v.get("checkpoint"):
            lines.append("\nProgress notes:\n" + security.wrap_untrusted(v["checkpoint"][-4000:], "goal progress"))
        return "\n".join(lines)
    open_ = goals(include_closed=False)
    if not open_:
        return "No open goals."
    return "\n".join(f"#{g['id']} {g['title']} [{g['status']}] "
                     f"{sum(1 for s in g['steps'] if s['status'] in ('done', 'skipped'))}/{len(g['steps'])} steps"
                     for g in open_)


GOAL_TOOLS = ["start_goal", "goal_status"]
