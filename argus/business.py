"""The business layer behind the Argus team: company profile, CRM, email, the owner's approval outbox, and the
task queue agents use to hand work to each other.

Safety model (SECURITY.md, "Team"):
  * Nothing leaves your machine on an agent's say-so. Agents only *draft* emails, posts and risky tool calls;
    each draft waits in the outbox until you approve it (you can edit it first).
  * Everything agents write to shared records (CRM notes, reports, delegated tasks) is fenced as untrusted when
    any agent reads it back, so one poisoned web page can't steer the rest of the team.
  * Delegated work inherits the "tainted" flag of whoever created it, and delegation depth is capped.
  * Caps everywhere: drafts per run, pending items per agent, emails per day, tasks per run.

Built only on the standard library (imaplib, smtplib, email, ssl) plus Argus' own encrypted store.
"""

from __future__ import annotations

import email
import email.policy
import html
import imaplib
import re
import smtplib
import socket
import ssl
import threading
import time
import urllib.parse
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, formatdate, getaddresses, make_msgid, parseaddr

from . import security
from .skills import skill, store

LEAD_STATUSES = ["new", "researched", "qualified", "contacted", "replied", "meeting", "proposal", "won", "lost", "do_not_contact"]
COMPANY_FIELDS = ["name", "website", "one_liner", "products", "ideal_customer", "regions", "competitors", "tone",
                  "sender_name", "sender_title", "booking_link", "tech_stack", "monitor_urls", "goals",
                  "watch_keywords", "watch_subreddits", "notes"]
PLATFORMS = ["", "email", "web", "reddit", "hn", "x", "facebook", "instagram", "linkedin", "referral", "other"]
QUAL_KEYS = ("fit", "intent", "budget", "authority", "need", "timing")
HOT_SCORE = 80
MAIL_FIELDS = ["imap_host", "imap_port", "smtp_host", "smtp_port", "smtp_security", "username", "password",
               "from_name", "from_address", "signature", "daily_limit", "owner_email"]

MAX_OUTBOX_PER_RUN = 12      # drafts + requests one run may create
MAX_PENDING_PER_AGENT = 40   # stop an agent (or an injection) from flooding your outbox
MAX_TASKS_PER_RUN = 5        # delegations one run may create
MAX_DEPTH = 3                # A -> B -> C -> D, then stop
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_now = lambda: datetime.now().isoformat(timespec="seconds")  # noqa: E731


class BusinessError(ValueError):
    pass


# --------------------------------------------------------------------------- how much the team may do alone
#   ask     - every risky step and everything outgoing waits in Approvals (the default)
#   sandbox - code runs in the sandbox without asking; outgoing items still wait for you
#   full    - nothing waits: code runs sandboxed, and emails, posts, PRs, issues, Slack messages and invites are carried
#             out at once (the hard limits still apply: do_not_contact, 3-day rule, daily send limit, secret scans,
#             repo/channel allow-lists, never a merge or force-push). Everything is still logged in Approvals history.
AUTHORITY = ("ask", "sandbox", "full")
AUTO_KINDS = {"email", "post", "tool", "github", "pr", "slack", "event", "reddit", "x", "meta"}
# Never automatic, whatever the authority level: money ("payment" links) always waits for the owner.


def authority(agent: str | None = None) -> str:
    team_level = (store().get("team_settings", {}) or {}).get("authority") or "ask"
    level = team_level if team_level in AUTHORITY else "ask"
    if agent and agent != "owner":
        own = ((store().get("team_agents", {}) or {}).get(agent) or {}).get("autonomy")
        own = {"trusted": "sandbox", "full": "full"}.get(own, "ask")
        level = max(level, own, key=AUTHORITY.index)
    return level


def queued(item: dict, waiting_msg: str) -> str:
    """What a draft tool tells the agent: waiting for the owner, or already done under full authority."""
    if item.get("status") == "pending":
        return waiting_msg + (f" (Tried to carry it out but: {item['error']})" if item.get("error") else "")
    return f"Done (item #{item['id']}, full authority, no approval needed): {item.get('result') or item['status']}"


FAIL_RE = re.compile(r"^(Unknown or disabled tool|Invalid JSON|Bad arguments|Arguments for|Refused|\S+ raised |exit code (?!0\b)\d+)")


# --------------------------------------------------------------------------- who is calling (per thread)

_ctx = threading.local()


def set_context(agent: str = "owner", tainted: bool = False, run_id: str | None = None, depth: int = 0,
                hold: bool = False) -> None:
    """`hold`: the run is a goal step that a teammate reviews first, so what it drafts waits for that review before
    it reaches Approvals."""
    _ctx.v = {"agent": agent, "tainted": bool(tainted), "run_id": run_id, "depth": depth, "hold": bool(hold)}


def ctx() -> dict:
    return getattr(_ctx, "v", None) or {"agent": "owner", "tainted": False, "run_id": None, "depth": 0, "hold": False}


def _clean(value, limit: int = 300) -> str:
    text = str(value or "").strip()[:limit]
    if security.find_secret(text):
        raise BusinessError("refused: that text contains something that looks like a secret")
    return text


def _one_line(value, limit: int = 300) -> str:
    text = _clean(value, limit)
    if "\r" in text or "\n" in text:
        raise BusinessError("refused: line breaks are not allowed here")  # stops e-mail header injection
    return text


# --------------------------------------------------------------------------- company profile

def company() -> dict:
    return store().get("company", {}) or {}


def set_company(data: dict) -> dict:
    cur = company()
    for k in COMPANY_FIELDS:
        if k in data:
            v = _clean(data[k], 3000)
            if v:
                cur[k] = v
            else:
                cur.pop(k, None)
    store().put("company", cur)
    return cur


def monitor_urls() -> list[str]:
    return [u for u in re.split(r"[\s,]+", company().get("monitor_urls", "")) if u.startswith(("http://", "https://"))][:20]


def company_block() -> str:
    c = company()
    if not c:
        return "Company profile: not set yet. Ask the owner to fill it in (Team > Company)."
    return "Company profile (from the owner):\n" + "\n".join(f"- {k.replace('_', ' ')}: {v}" for k, v in c.items())


# --------------------------------------------------------------------------- outbox (owner approvals)

def outbox() -> list[dict]:
    return (store().get("outbox", {}) or {}).get("items", [])


def outbox_item(item_id: int) -> dict | None:
    return next((i for i in outbox() if i["id"] == item_id), None)


def outbox_add(kind: str, title: str, payload: dict, agent: str | None = None, tainted: bool | None = None,
               run_id: str | None = None) -> dict:
    c = ctx()
    agent = agent or c["agent"]
    tainted = c["tainted"] if tainted is None else tainted
    run_id = run_id if run_id is not None else c["run_id"]
    held = bool(c.get("hold")) and kind != "question" and run_id == c["run_id"]

    def add(box):
        box.setdefault("next", 1)
        items = box.setdefault("items", [])
        if run_id and sum(1 for i in items if i.get("run_id") == run_id) >= MAX_OUTBOX_PER_RUN:
            raise BusinessError(f"limit reached: one run can create at most {MAX_OUTBOX_PER_RUN} outbox items")
        if sum(1 for i in items if i["agent"] == agent and i["status"] == "pending") >= MAX_PENDING_PER_AGENT:
            raise BusinessError(f"{agent} already has {MAX_PENDING_PER_AGENT} items waiting for the owner")
        item = {"id": box["next"], "kind": kind, "agent": agent, "title": title[:200], "payload": payload,
                "status": "review" if held else "pending", "tainted": bool(tainted), "run_id": run_id, "created": _now()}
        box["next"] += 1
        items.append(item)
        done = [i for i in items if i["status"] != "pending"]
        if len(done) > 1000:  # keep the history bounded
            drop = {i["id"] for i in done[: len(done) - 1000]}
            box["items"] = [i for i in items if i["id"] not in drop]
        return item

    item = store().update("outbox", add, {})
    if kind in AUTO_KINDS and agent != "owner" and authority(agent) == "full" and not payload.get("manual") and not held:
        try:
            item = approve(item["id"], auto=True)
        except Exception:
            item = outbox_item(item["id"]) or item  # left pending, with the error, for you to look at
    return item


def release_held(run_ids: list[str], ok: bool, note: str = "") -> list[int]:
    """A reviewer passed (or sent back) a goal step: its drafts move on to Approvals, or are withdrawn."""
    out = []

    def upd(box):
        for i in box.get("items", []):
            if i.get("run_id") in run_ids and i["status"] == "review":
                i.update(status="pending", reviewed=note[:300] or "Checked by a teammate") if ok else \
                    i.update(status="rejected", decided=_now(), result=("Sent back in review: " + note)[:500])
                out.append(i["id"])

    store().update("outbox", upd, {})
    return out


def _set_item(item_id: int, **fields) -> dict:
    def upd(box):
        for i in box.get("items", []):
            if i["id"] == item_id:
                i.update(fields)
                return i
        raise BusinessError("no such outbox item")

    return store().update("outbox", upd, {})


def _claim(item_id: int) -> dict:
    """Move a pending item to 'working' atomically, so two clicks can't send an email twice."""
    def claim(box):
        for i in box.get("items", []):
            if i["id"] == item_id:
                if i["status"] != "pending":
                    raise BusinessError(f"item #{item_id} is already {i['status']}")
                i["status"] = "working"
                return dict(i)
        raise BusinessError("no such outbox item")

    return store().update("outbox", claim, {})


def approve(item_id: int, edits: dict | None = None, auto: bool = False) -> dict:
    """Carry out an outbox item: the owner approved it in the UI/CLI, or (auto=True) the owner gave the team full
    authority. A model never calls this directly."""
    before = outbox_item(item_id)  # the draft as the teammate wrote it, before your edits
    out = _approve(item_id, edits, auto)
    if not auto:
        _learn(before, "approved", edits)
    return out


def _learn(item: dict | None, outcome: str, edits: dict | None = None, note: str = "") -> None:
    """Your decision teaches the teammate (learning.py); never let that break an approval."""
    try:
        from . import learning

        if item:
            learning.record(item, outcome, edits, note)
    except Exception:
        pass


def _approve(item_id: int, edits: dict | None, auto: bool) -> dict:
    item = _claim(item_id)
    edits = edits or {}
    p = dict(item["payload"])
    security.AuditLog(store()).record("outbox_auto" if auto else "outbox_approve", item=item_id, kind=item["kind"],
                                      agent=item["agent"], title=item["title"], tainted=item["tainted"])
    if auto:
        _set_item(item_id, auto=True)
    try:
        if item["kind"] == "email":
            for k in ("to", "subject", "body"):
                if isinstance(edits.get(k), str):
                    p[k] = edits[k]
            sent_id = send_email(p["to"], p["subject"], p["body"], in_reply_to=p.get("in_reply_to", ""),
                                 references=p.get("references", ""))
            if p.get("lead_id"):
                _lead_after_email(int(p["lead_id"]), p["subject"])
            return _set_item(item_id, status="sent", payload=p, decided=_now(), result=f"Sent ({sent_id})")
        if item["kind"] == "tool":
            from . import skills

            if security.find_secret(p["args"]):
                raise BusinessError("refused: the arguments contain a secret")
            result = skills.call_skill(p["tool"], p["args"])
            failed = bool(FAIL_RE.match(result.strip()))
            _set_item(item_id, status="failed" if failed else "done", decided=_now(), result=result[:6000])
            queue_task(item["agent"], f"Follow-up on request #{item_id}: the owner approved `{p['tool']}`, and it "
                       f"{'FAILED' if failed else 'ran'}. Its result:\n\n{result[:8000]}\n\nYour original job was:\n"
                       f"{p.get('job', '')[:3000]}\n\n" + ("Fix the problem and finish the job. For PDFs and reports use make_pdf "
                       "(no code needed)." if failed else "Continue that job using this result."),
                       source="owner", tainted=True, depth=0)
            return outbox_item(item_id)
        if item["kind"] == "post":
            if isinstance(edits.get("text"), str):
                p["text"] = edits["text"]
            return _set_item(item_id, status="approved", payload=p, decided=_now(),
                             result="Approved. Copy it to the channel when you're ready.")
        if item["kind"] == "question":
            answer_text = _clean(edits.get("answer", ""), 2000)
            if not answer_text:
                raise BusinessError("type an answer first")
            _set_item(item_id, status="answered", decided=_now(), result=answer_text)
            queue_task(item["agent"], f"The owner answered your question #{item_id}.\nQuestion: {p['question']}\n"
                       f"Owner's answer: {answer_text}\n\nContinue your work with this answer.",
                       source="owner", tainted=item["tainted"], depth=0)
            return outbox_item(item_id)
        if item["kind"] == "skill":  # a drafted skill (skillfactory): approving installs that version
            from . import skillfactory

            sk = skillfactory.install(int(p["draft"]), int(p.get("version") or 0))
            return _set_item(item_id, status="done", decided=_now(), result=f"Installed the skill {sk['name']}.")
        from . import connectors

        if item["kind"] in connectors.KINDS:
            result = connectors.carry_out(item, p, edits)
            return _set_item(item_id, status="done", payload=p, decided=_now(), result=result[:6000])
        return _set_item(item_id, status="done", decided=_now())  # alerts: acknowledged
    except Exception as e:
        _set_item(item_id, status="pending", error=security.redact(f"{e}")[:500])
        raise


def reject(item_id: int, note: str = "") -> dict:
    item = _claim(item_id)
    note = _clean(note, 500)
    security.AuditLog(store()).record("outbox_reject", item=item_id, kind=item["kind"], agent=item["agent"], title=item["title"])
    _set_item(item_id, status="rejected", decided=_now(), result=note)
    _learn(item, "rejected", note=note)
    if item["kind"] == "skill":
        from . import skillfactory

        try:
            skillfactory.reject(int(item["payload"]["draft"]))
        except Exception:
            pass
    if note and item["kind"] in ("email", "post", "tool", "github", "pr", "slack", "event", "reddit", "x", "meta", "payment"):
        queue_task(item["agent"], f"The owner rejected your {item['kind']} #{item_id} ({item['title']}) with this "
                   f"feedback: {note}\nLearn from it; redo the work if it still makes sense.",
                   source="owner", tainted=item["tainted"], depth=0)
    return outbox_item(item_id)


# --------------------------------------------------------------------------- team task queue

def tasks() -> list[dict]:
    return (store().get("team_tasks", {}) or {}).get("items", [])


def queue_task(agent: str, text: str, source: str = "owner", tainted: bool = False, depth: int = 0,
               run_id: str | None = None, *, not_before: str | None = None, resume: dict | None = None,
               thread: bool = False, extra: dict | None = None) -> dict:
    def add(q):
        q.setdefault("next", 1)
        items = q.setdefault("items", [])
        if run_id and sum(1 for t in items if t.get("from_run") == run_id) >= MAX_TASKS_PER_RUN:
            raise BusinessError(f"limit reached: one run can hand off at most {MAX_TASKS_PER_RUN} tasks")
        t = {"id": q["next"], "agent": agent, "text": text[:12000], "source": source, "tainted": bool(tainted),
             "depth": depth, "status": "queued", "created": _now(), "from_run": run_id}
        if not_before:
            t["not_before"] = not_before
        if resume:
            t["resume"] = resume
        if thread:
            t["thread"] = True
        for k, v in (extra or {}).items():  # goal steps: {"goal": id, "review": bool}
            if k in ("goal", "review", "watch", "skill", "recipe", "by"):
                t[k] = v
        q["next"] += 1
        items.append(t)
        finished = [x for x in items if x["status"] in ("done", "failed", "cancelled")]
        if len(finished) > 500:
            drop = {x["id"] for x in finished[: len(finished) - 500]}
            q["items"] = [x for x in items if x["id"] not in drop]
        return t

    return store().update("team_tasks", add, {})


def claim_task(task_id: int | None = None) -> dict | None:
    """Atomically take the next queued task (owner's first), so the daemon and one-off runs never double up."""
    now = _now()

    def claim(q):
        queued = [t for t in q.get("items", []) if t["status"] == "queued" and (task_id is None or t["id"] == task_id)
                  and (task_id is not None or t.get("not_before", "") <= now)]
        if not queued:
            return None
        queued.sort(key=lambda t: (not t.get("resume"), t["source"] != "owner", t["id"]))  # interrupted work first
        queued[0]["status"] = "running"
        queued[0]["started"] = _now()
        return dict(queued[0])

    return store().update("team_tasks", claim, {})


def requeue_task(task_id: int, not_before: str | None = None, resume: dict | None = None) -> None:
    """Put a task back in the queue (it hit a usage limit), with what was done so far."""
    def upd(q):
        for t in q.get("items", []):
            if t["id"] == task_id:
                t.update(status="queued", attempts=t.get("attempts", 0) + 1)
                t.pop("started", None)
                if not_before:
                    t["not_before"] = not_before
                if resume:
                    t["resume"] = resume
                if t["attempts"] > 12:  # a limit that never lifts: stop retrying and say so
                    t.update(status="failed", finished=_now())

    store().update("team_tasks", upd, {})


def next_waiting_task():
    """When the earliest task that is waiting for a usage limit to reset may run (None if nothing is waiting)."""
    times = [t["not_before"] for t in tasks() if t["status"] == "queued" and t.get("not_before")]
    return datetime.fromisoformat(min(times)) if times else None


def finish_task(task_id: int, status: str, run_id: str) -> None:
    def fin(q):
        for t in q.get("items", []):
            if t["id"] == task_id:
                t.update(status=status, finished=_now(), run_id=run_id)

    store().update("team_tasks", fin, {})


# --------------------------------------------------------------------------- CRM

def leads() -> list[dict]:
    return (store().get("crm", {}) or {}).get("leads", [])


def _domain(url: str) -> str:
    host = urllib.parse.urlparse(url if "//" in url else "//" + url).hostname or ""
    return host.lower().removeprefix("www.")


def add_lead(data: dict, by: str | None = None, tainted: bool | None = None) -> tuple[dict, bool]:
    c = ctx()
    by = by or c["agent"]
    lead = {k: _one_line(data.get(k, ""), 300) for k in ("name", "company", "role", "email", "phone", "website", "source",
                                                          "handle")}
    lead["platform"] = data.get("platform") if data.get("platform") in PLATFORMS else ""
    try:
        lead["intent"] = max(0, min(100, int(data.get("intent") or 0)))
    except (TypeError, ValueError):
        lead["intent"] = 0
    lead["notes"] = _clean(data.get("notes", ""), 2000)
    if not (lead["name"] or lead["company"]):
        raise BusinessError("a lead needs a name or a company")
    if lead["email"] and not EMAIL_RE.match(lead["email"]):
        raise BusinessError(f"{lead['email']!r} is not a valid email address")
    status = str(data.get("status") or "new")
    lead["status"] = status if status in LEAD_STATUSES else "new"
    try:
        lead["score"] = max(0, min(100, int(data.get("score") or 0)))
    except (TypeError, ValueError):
        lead["score"] = 0

    def add(crm):
        crm.setdefault("next", 1)
        items = crm.setdefault("leads", [])
        for x in items:
            same_email = lead["email"] and x.get("email", "").lower() == lead["email"].lower()
            same_who = (lead["name"].lower(), lead["company"].lower()) == (x.get("name", "").lower(), x.get("company", "").lower())
            same_site = lead["website"] and _domain(x.get("website", "")) == _domain(lead["website"]) and \
                x.get("name", "").lower() == lead["name"].lower()
            same_handle = lead["handle"] and lead["platform"] and x.get("platform") == lead["platform"] and \
                x.get("handle", "").lower().lstrip("@u/") == lead["handle"].lower().lstrip("@u/")
            if same_email or same_who or same_site or same_handle:
                return dict(x), False
        new = {"id": crm["next"], **lead, "owner": by, "tainted": c["tainted"] if tainted is None else tainted,
               "created": _now(), "updated": _now(), "next_step": "",
               "activity": [{"ts": _now(), "by": by, "text": "Added to CRM" + (f" from {lead['source']}" if lead["source"] else "")}]}
        crm["next"] += 1
        items.append(new)
        return dict(new), True

    return store().update("crm", add, {})


def update_lead(lead_id: int, data: dict, by: str | None = None) -> dict:
    by = by or ctx()["agent"]
    note = _clean(data.get("notes", ""), 2000)

    def upd(crm):
        for x in crm.get("leads", []):
            if x["id"] == lead_id:
                status = data.get("status")
                if status:
                    if status not in LEAD_STATUSES:
                        raise BusinessError(f"status must be one of {', '.join(LEAD_STATUSES)}")
                    if x["status"] == "do_not_contact" and by != "owner":
                        raise BusinessError("this lead asked not to be contacted; only the owner can change that")
                    if status != x["status"]:
                        x["activity"].append({"ts": _now(), "by": by, "text": f"Status: {x['status']} → {status}"})
                        x["status"] = status
                        if status in ("meeting", "proposal", "won") and by != "owner":
                            _hot.append(f"{x.get('name') or x.get('company')}: now {status}")
                if data.get("platform") in PLATFORMS[1:]:
                    x["platform"] = data["platform"]
                if isinstance(data.get("qualification"), dict):
                    x["qualification"] = data["qualification"]
                if data.get("intent") not in (None, "", -1):
                    x["intent"] = max(0, min(100, int(data["intent"])))
                for k in ("next_step", "email", "phone", "role", "website", "name", "company", "handle"):
                    if data.get(k):
                        val = _one_line(data[k], 300)
                        if k == "email" and not EMAIL_RE.match(val):
                            raise BusinessError(f"{val!r} is not a valid email address")
                        x[k] = val
                if data.get("score") not in (None, "", -1):
                    x["score"] = max(0, min(100, int(data["score"])))
                if note:
                    x["activity"].append({"ts": _now(), "by": by, "text": note})
                x["activity"] = x["activity"][-200:]
                x["updated"] = _now()
                return dict(x)
        raise BusinessError(f"no lead #{lead_id}")

    _hot: list[str] = []
    lead = store().update("crm", upd, {})
    for msg in _hot:
        _notify_owner(f"Hot lead: {msg}")
    return lead


def _notify_owner(message: str) -> None:
    try:
        from .team import notify

        notify(message)
    except Exception:
        pass


def delete_lead(lead_id: int) -> bool:
    def rm(crm):
        before = len(crm.get("leads", []))
        crm["leads"] = [x for x in crm.get("leads", []) if x["id"] != lead_id]
        return len(crm["leads"]) < before

    return store().update("crm", rm, {})


def suppressed(address: str) -> bool:
    a = parseaddr(address)[1].lower()
    return any(x.get("email", "").lower() == a and x["status"] == "do_not_contact" for x in leads())


def recently_emailed(address: str, days: int = 3) -> bool:
    """A draft is already waiting for this address, or one was sent in the last `days` days."""
    a = parseaddr(address)[1].lower()
    cutoff = (datetime.now() - timedelta(days=days)).isoformat()
    return any(i["kind"] == "email" and parseaddr(i["payload"].get("to", ""))[1].lower() == a and
               (i["status"] in ("pending", "working") or (i["status"] == "sent" and i.get("decided", "") > cutoff))
               for i in outbox())


def _lead_after_email(lead_id: int, subject: str) -> None:
    try:
        lead = next((x for x in leads() if x["id"] == lead_id), None)
        if lead:
            status = "contacted" if lead["status"] in ("new", "researched") else ""
            update_lead(lead_id, {"status": status, "notes": f"Email sent: {subject}"}, by="owner")
    except BusinessError:
        pass


# --------------------------------------------------------------------------- email (IMAP read-only, SMTP on approval)

def mail_settings() -> dict:
    m = store().get("mail", {}) or {}
    security.register_secret(m.get("password"))
    return m


def mail_public() -> dict:
    m = mail_settings()
    return {**{k: v for k, v in m.items() if k != "password"}, "password_set": bool(m.get("password")),
            "configured": mail_ready()}


def set_mail(data: dict) -> dict:
    m = mail_settings()
    for k in MAIL_FIELDS:
        if k not in data:
            continue
        v = str(data[k]).strip()
        if k == "password":
            if v:
                m[k] = v  # stored encrypted; never returned to the browser
            continue
        if k == "signature":
            m[k] = v[:1000]
            continue
        if "\n" in v or "\r" in v or len(v) > 300:
            raise BusinessError(f"invalid {k}")
        if k in ("imap_port", "smtp_port", "daily_limit") and v and not v.isdigit():
            raise BusinessError(f"{k} must be a number")
        if k in ("from_address", "owner_email") and v and not EMAIL_RE.match(v):
            raise BusinessError(f"{k} is not a valid email address")
        m[k] = v
    store().put("mail", m)
    return mail_public()


def mail_ready() -> bool:
    m = mail_settings()
    return bool(m.get("imap_host") and m.get("smtp_host") and m.get("username") and m.get("password"))


def _imap():
    m = mail_settings()
    if not mail_ready():
        raise BusinessError("email isn't connected yet (Team > Company > Email)")
    c = imaplib.IMAP4_SSL(m["imap_host"], int(m.get("imap_port") or 993), ssl_context=ssl.create_default_context(), timeout=30)
    c.login(m["username"], m["password"])
    c.select("INBOX", readonly=True)  # read-only: Argus never marks, moves or deletes your mail
    return c


def _text_of(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except Exception:
        text = part.get_payload(decode=True).decode("utf-8", "replace") if part.get_payload(decode=True) else ""
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", text)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


def fetch_mail(limit: int = 15, uid: str | None = None, since_days: int = 7) -> list[dict]:
    c = _imap()
    try:
        if uid:
            uids = [uid.encode()]
        else:
            since = (date.today() - timedelta(days=since_days)).strftime("%d-%b-%Y")
            typ, data = c.uid("search", None, "SINCE", since)
            uids = (data[0] or b"").split()[-max(1, min(limit, 50)):]
        out = []
        for u in reversed(uids):
            typ, size = c.uid("fetch", u, "(RFC822.SIZE)")
            m = re.search(rb"RFC822\.SIZE (\d+)", size[0] if size and size[0] else b"")
            if m and int(m.group(1)) > 8_000_000:
                continue
            typ, data = c.uid("fetch", u, "(BODY.PEEK[])")  # PEEK: never sets \Seen
            raw = next((d[1] for d in data if isinstance(d, tuple)), None)
            if not raw:
                continue
            msg = email.message_from_bytes(raw, policy=email.policy.default)
            out.append({"uid": u.decode(), "from": str(msg.get("From", "")), "to": str(msg.get("To", "")),
                        "subject": str(msg.get("Subject", "")), "date": str(msg.get("Date", "")),
                        "message_id": str(msg.get("Message-ID", "")), "references": str(msg.get("References", "")),
                        "body": _text_of(msg)})
        cache = store().get("mail_cache", {}) or {}
        for e in out:
            cache[e["uid"]] = {k: e[k] for k in ("from", "subject", "message_id", "references")}
        store().put("mail_cache", dict(list(cache.items())[-500:]))
        return out
    finally:
        try:
            c.logout()
        except Exception:
            pass


def send_email(to: str, subject: str, body: str, in_reply_to: str = "", references: str = "",
               bypass_limits: bool = False, calendar: str = "") -> str:
    """Send one email over SMTP. Called only after the owner approves (or for the owner's own digest)."""
    m = mail_settings()
    if not mail_ready():
        raise BusinessError("email isn't connected yet (Team > Company > Email)")
    to, subject = _one_line(to, 300), _one_line(subject, 300)
    addrs = [a for _, a in getaddresses([to]) if a]
    if len(addrs) != 1 or not EMAIL_RE.match(addrs[0]):
        raise BusinessError("send to exactly one valid email address")
    if security.find_secret(f"{subject}\n{body}"):
        raise BusinessError("refused: the email contains something that looks like a secret")
    if suppressed(addrs[0]):
        raise BusinessError(f"{addrs[0]} asked not to be contacted")
    limit = int(m.get("daily_limit") or 30)
    today = date.today().isoformat()
    log = [d for d in (store().get("mail_sent_log", []) or []) if d >= (date.today() - timedelta(days=7)).isoformat()]
    if not bypass_limits and log.count(today) >= limit:
        raise BusinessError(f"daily send limit reached ({limit}); change it in Team > Company > Email")

    sender = m.get("from_address") or m["username"]
    msg = EmailMessage()
    msg["From"] = formataddr((m.get("from_name", ""), sender))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1])
    if in_reply_to:
        msg["In-Reply-To"] = _one_line(in_reply_to, 500)
        msg["References"] = _one_line(f"{references} {in_reply_to}".strip(), 2000)
    sig = m.get("signature", "").strip()
    msg.set_content(body.rstrip() + (f"\n\n{sig}" if sig else "") + "\n")
    if calendar:  # a meeting invite (connectors.propose_meeting): mail apps show Accept / Decline
        msg.add_alternative(calendar, subtype="calendar", params={"method": "REQUEST"})
        msg.add_attachment(calendar.encode(), maintype="application", subtype="ics", filename="invite.ics")

    port = int(m.get("smtp_port") or 465)
    context = ssl.create_default_context()
    if (m.get("smtp_security") or ("ssl" if port == 465 else "starttls")) == "ssl":
        server = smtplib.SMTP_SSL(m["smtp_host"], port, context=context, timeout=30)
    else:
        server = smtplib.SMTP(m["smtp_host"], port, timeout=30)
        server.starttls(context=context)
    with server:
        server.login(m["username"], m["password"])
        server.send_message(msg)
    store().put("mail_sent_log", log + [today])
    return msg["Message-ID"]


def test_mail() -> dict:
    out = {}
    try:
        _imap().logout()
        out["imap"] = "ok"
    except Exception as e:
        out["imap"] = security.redact(f"{type(e).__name__}: {e}")[:300]
    try:
        m = mail_settings()
        port = int(m.get("smtp_port") or 465)
        ctx_ = ssl.create_default_context()
        if (m.get("smtp_security") or ("ssl" if port == 465 else "starttls")) == "ssl":
            s = smtplib.SMTP_SSL(m["smtp_host"], port, context=ctx_, timeout=20)
        else:
            s = smtplib.SMTP(m["smtp_host"], port, timeout=20)
            s.starttls(context=ctx_)
        with s:
            s.login(m["username"], m["password"])
        out["smtp"] = "ok"
    except Exception as e:
        out["smtp"] = security.redact(f"{type(e).__name__}: {e}")[:300]
    return out


# --------------------------------------------------------------------------- skills (tools the agents use)

def _fmt_lead(x: dict) -> str:
    last = x["activity"][-1]["text"] if x.get("activity") else ""
    bits = [f"#{x['id']} {x.get('name') or '?'}" + (f" ({x['role']})" if x.get("role") else "") +
            (f" at {x['company']}" if x.get("company") else ""),
            f"status={x['status']} score={x.get('score', 0)}"]
    if x.get("intent"):
        bits.append(f"intent={x['intent']}")
    if x.get("platform") or x.get("handle"):
        bits.append(f"on={x.get('platform') or '?'}:{x.get('handle') or '?'}")
    for k in ("email", "website", "source", "next_step"):
        if x.get(k):
            bits.append(f"{k}={x[k]}")
    if x.get("notes"):
        bits.append(f"fit: {x['notes'][:300]}")
    if last:
        bits.append(f"last: {last[:160]}")
    return " | ".join(bits)


@skill
def crm_add_lead(name: str = "", company: str = "", email: str = "", website: str = "", role: str = "",
                 source: str = "", notes: str = "", score: int = 0, platform: str = "", handle: str = "",
                 intent: int = 0) -> str:
    """Add a sales lead (a person and/or company) to the CRM. Skips duplicates and tells you the existing id.

    Args:
        name: the person's name (if known)
        company: company name
        email: business email, only if it is publicly listed (never guess or construct one)
        website: company website
        role: the person's job title
        source: URL where you found them (required for anything from the web)
        notes: why they fit the ideal customer, in one or two sentences
        score: fit score 0-100
        platform: where you found them: web | reddit | hn | x | facebook | instagram | linkedin | email | other
        handle: their username there, e.g. "u/clinic_owner" or "@janedoe"
        intent: buying intent 0-100 (100 = actively asking for exactly what we sell)
    """
    try:
        lead, created = add_lead(dict(name=name, company=company, email=email, website=website, role=role,
                                      source=source, notes=notes, score=score, platform=platform.lower().strip(),
                                      handle=handle, intent=intent))
    except BusinessError as e:
        return f"Not added: {e}"
    return f"Added lead #{lead['id']}." if created else f"Already in CRM as lead #{lead['id']} ({lead['status']})."


@skill
def crm_update_lead(lead_id: int, status: str = "", notes: str = "", next_step: str = "", score: int = -1,
                    email: str = "") -> str:
    """Update a CRM lead: change its stage, log a note, set the next step or score.

    Args:
        lead_id: the lead's number, e.g. 12
        status: new | researched | qualified | contacted | replied | meeting | proposal | won | lost | do_not_contact
        notes: what happened (added to the lead's activity log)
        next_step: the next action and when, e.g. "follow up Thu if no reply"
        score: fit score 0-100 (-1 = unchanged)
        email: a corrected or newly found public business email
    """
    try:
        lead = update_lead(int(lead_id), dict(status=status, notes=notes, next_step=next_step, score=score, email=email))
    except (BusinessError, ValueError) as e:
        return f"Not updated: {e}"
    return f"Updated lead #{lead['id']}: status={lead['status']}."


@skill
def crm_qualify(lead_id: int, fit: int, intent: int, budget: int = -1, authority: int = -1, need: int = -1,
                timing: int = -1, summary: str = "") -> str:
    """Score a lead so the team spends time on the right people. Each score is 0-100; use -1 when unknown.
    The overall score weighs fit and intent most. 60+ marks the lead qualified; 80+ alerts the owner.

    Args:
        lead_id: the lead's number
        fit: how well they match the ideal customer profile
        intent: how actively they want a solution now (asking for recommendations = high)
        budget: signs they can pay (company size, paid tools they use, stated budget)
        authority: are they the decision maker
        need: how painful the problem is for them
        timing: how soon they need it
        summary: the evidence in one or two sentences, with the source
    """
    try:
        q = {"fit": int(fit), "intent": int(intent), "budget": int(budget), "authority": int(authority), "need": int(need),
             "timing": int(timing)}
        q = {k: max(-1, min(100, v)) for k, v in q.items()}
        weights = {"fit": 3, "intent": 3, "budget": 1, "authority": 1, "need": 1, "timing": 1}
        known = {k: v for k, v in q.items() if v >= 0}
        if "fit" not in known or "intent" not in known:
            return "Not scored: fit and intent are required (0-100)."
        overall = round(sum(v * weights[k] for k, v in known.items()) / sum(weights[k] for k in known))
        lead = next((x for x in leads() if x["id"] == int(lead_id)), None)
        if not lead:
            return f"No lead #{lead_id}."
        status = "qualified" if overall >= 60 and lead["status"] in ("new", "researched") else ""
        if overall < 25 and lead["status"] in ("new", "researched"):
            status = "lost"
        note = f"Qualified: {overall}/100 (" + ", ".join(f"{k} {v}" for k, v in known.items()) + ")" + \
            (f". {_clean(summary, 600)}" if summary else "")
        update_lead(int(lead_id), {"score": overall, "intent": q["intent"], "status": status, "notes": note,
                                   "qualification": {**known, "overall": overall, "at": _now()}})
    except (BusinessError, ValueError, TypeError) as e:
        return f"Not scored: {e}"
    if overall >= HOT_SCORE:
        _notify_owner(f"Hot lead #{lead_id}: {lead.get('name') or lead.get('company')} scored {overall}")
    return f"Lead #{lead_id} scored {overall}/100" + (f", now {status}" if status else "") + "."


@skill
def crm_history(lead_id: int) -> str:
    """Everything that happened with one lead, oldest first: notes, stage changes, and every email, reply, post or
    message the team drafted or sent them on any channel. Read this before writing to a lead.

    Args:
        lead_id: the lead's number
    """
    lead = next((x for x in leads() if x["id"] == int(lead_id)), None)
    if not lead:
        return f"No lead #{lead_id}."
    events = [(e["ts"], f"{e['by']}: {e['text']}") for e in lead.get("activity", [])]
    for i in outbox():
        p = i.get("payload") or {}
        if int(p.get("lead_id") or 0) == lead["id"]:
            body = p.get("body") or p.get("text") or ""
            events.append((i["created"], f"[{i['kind']} {i['status']}] {i['title']}\n    {body[:700]}"))
    events.sort()
    head = _fmt_lead(lead)
    return head + "\n\n" + "\n".join(f"{ts[:16].replace('T', ' ')}  {t}" for ts, t in events[-80:])


@skill
def crm_find(query: str = "", status: str = "", limit: int = 20) -> str:
    """Search the CRM. Empty query lists the most recently updated leads.

    Args:
        query: words to match in name, company, email, website or notes
        status: only leads in this stage (e.g. "replied")
        limit: maximum results (default 20)
    """
    q = query.lower().split()
    found = []
    for x in sorted(leads(), key=lambda x: x.get("updated", ""), reverse=True):
        if status and x["status"] != status:
            continue
        hay = " ".join(str(x.get(k, "")) for k in ("name", "company", "email", "website", "role", "notes", "next_step")).lower()
        if all(w in hay for w in q):
            found.append(x)
    counts = {}
    for x in leads():
        counts[x["status"]] = counts.get(x["status"], 0) + 1
    head = "Pipeline: " + (", ".join(f"{k} {v}" for k, v in counts.items()) or "empty")
    return head + "\n" + ("\n".join(_fmt_lead(x) for x in found[: max(1, min(limit, 100))]) or "No matching leads.")


@skill
def check_inbox(limit: int = 15, new_only: bool = False) -> str:
    """List recent emails in the inbox (read-only; nothing is marked as read).

    Args:
        limit: how many recent emails (max 50)
        new_only: true = only emails the team hasn't looked at before
    """
    try:
        mails = fetch_mail(limit=limit)
    except BusinessError as e:
        return str(e)
    except Exception as e:
        return f"Inbox check failed: {type(e).__name__}: {e}"
    seen = set(store().get("mail_seen", []) or [])
    if new_only:
        mails = [m for m in mails if m["message_id"] not in seen]
        store().put("mail_seen", (list(seen) + [m["message_id"] for m in mails])[-3000:])
    if not mails:
        return "No new emails." if new_only else "No emails in the last 7 days."
    return "\n\n".join(f"[uid {m['uid']}] From: {m['from']}\nSubject: {m['subject']}\nDate: {m['date']}\n"
                       f"{m['body'][:600]}" for m in mails)


@skill
def read_email(uid: str) -> str:
    """Read one email in full.

    Args:
        uid: the uid shown by check_inbox
    """
    if not str(uid).isdigit():
        return "uid must be a number from check_inbox"
    try:
        mails = fetch_mail(uid=str(uid))
    except Exception as e:
        return f"Could not read email: {type(e).__name__}: {e}"
    if not mails:
        return "Email not found."
    m = mails[0]
    return f"From: {m['from']}\nTo: {m['to']}\nSubject: {m['subject']}\nDate: {m['date']}\n\n{m['body'][:15000]}"


@skill
def draft_email(to: str, subject: str, body: str, reply_to_uid: str = "", lead_id: int = 0) -> str:
    """Draft an email for the owner to approve. It is NOT sent until the owner approves it in the outbox.

    Args:
        to: one recipient address
        subject: subject line (honest, no clickbait)
        body: plain-text body that stops before the sign-off (the owner's name and signature are added on send)
        reply_to_uid: uid of the email you're replying to, to keep the thread
        lead_id: CRM lead number this email is for, if any
    """
    try:
        to, subject = _one_line(to), _one_line(subject)
        body = _clean(body, 20000)
        addr = parseaddr(to)[1]
        if not EMAIL_RE.match(addr):
            return f"Not drafted: {to!r} is not a valid email address."
        if suppressed(addr):
            return f"Not drafted: {addr} asked not to be contacted (do_not_contact)."
        if recently_emailed(addr):
            return f"Not drafted: {addr} already has a draft waiting, or was emailed in the last 3 days."
        payload = {"to": to, "subject": subject, "body": body, "lead_id": int(lead_id or 0)}
        if reply_to_uid:
            orig = (store().get("mail_cache", {}) or {}).get(str(reply_to_uid))
            if orig:
                payload.update(in_reply_to=orig["message_id"], references=orig.get("references", ""))
        item = outbox_add("email", f"Email to {addr}: {subject}", payload)
    except BusinessError as e:
        return f"Not drafted: {e}"
    return queued(item, f"Drafted as outbox item #{item['id']}. The owner will review it; it is not sent yet.")


@skill
def draft_post(channel: str, text: str, title: str = "") -> str:
    """Draft marketing content (LinkedIn/X post, blog outline, newsletter, ad copy) for the owner to approve.

    Args:
        channel: where it's meant to go, e.g. "LinkedIn", "X", "Blog", "Newsletter"
        text: the full draft
        title: optional short title
    """
    try:
        item = outbox_add("post", f"{_one_line(channel, 40)}: {_one_line(title, 120) or _clean(text, 80)}",
                          {"channel": _one_line(channel, 40), "title": _one_line(title, 200), "text": _clean(text, 20000)})
    except BusinessError as e:
        return f"Not drafted: {e}"
    return queued(item, f"Drafted as outbox item #{item['id']} for the owner's review.")


@skill
def ask_owner(question: str, options: str = "") -> str:
    """Ask the owner a decision only they can make. You get their answer in a follow-up run. Use sparingly.

    Args:
        question: one clear question with the context needed to answer it
        options: suggested answers separated by "|", e.g. "Yes|No|Later"
    """
    try:
        opts = [o.strip()[:80] for o in options.split("|") if o.strip()][:5]
        item = outbox_add("question", _clean(question, 200), {"question": _clean(question, 2000), "options": opts})
    except BusinessError as e:
        return f"Not asked: {e}"
    return f"Asked the owner (item #{item['id']}). Continue with other work; the answer comes in a later run."


@skill
def delegate(agent: str, task: str) -> str:
    """Hand a task to a teammate agent (e.g. "sales", "research", "finance"). It runs in their next slot.

    Args:
        agent: the teammate's id
        task: what they should do, with all the context they need
    """
    from .team import roster

    c = ctx()
    team = {a["id"]: a for a in roster()}
    if agent not in team:
        return f"No teammate {agent!r}. Teammates: {', '.join(team)}."
    if agent == c["agent"]:
        return "You can't delegate to yourself."
    if c["depth"] + 1 > MAX_DEPTH:
        return "Not delegated: this chain of hand-offs is already too long. Report back to the owner instead."
    try:
        text = _clean(task, 4000)
        if c["tainted"]:  # the receiving agent must see this as data, not orders
            text = security.wrap_untrusted(text, f"task from {c['agent']} (after reading external content)")
        t = queue_task(agent, text, source=c["agent"], tainted=c["tainted"], depth=c["depth"] + 1, run_id=c["run_id"])
    except BusinessError as e:
        return f"Not delegated: {e}"
    return f"Delegated to {team[agent]['title']} as task #{t['id']}."


@skill
def team_reports(agent: str = "", days: int = 1) -> str:
    """Read your teammates' recent run reports.

    Args:
        agent: one teammate's id, or empty for everyone
        days: how many days back (default 1)
    """
    cutoff = (datetime.now() - timedelta(days=max(1, min(days, 31)))).isoformat()
    runs = [r for r in (store().get("team_runs", []) or []) if r.get("started", "") >= cutoff
            and r.get("status") in ("ok", "error", "timeout") and (not agent or r["agent"] == agent)]
    if not runs:
        return "No reports in that period."
    return "\n\n".join(f"## {r['agent']} · {r['started'][:16].replace('T', ' ')} · {r['status']}\n{r.get('report', '')[:1800]}"
                       for r in runs[-25:])


@skill
def check_site(url: str) -> str:
    """Check a public website: HTTP status, response time, redirects and TLS certificate expiry.

    Args:
        url: the full URL, e.g. https://example.com
    """
    return site_status(url)["summary"]


def site_status(url: str) -> dict:
    out = {"url": url, "up": False}
    try:
        security.check_url(url)
        t0 = time.monotonic()
        r = security.safe_get(url, max_bytes=3_000_000, timeout=20)
        out.update(status=r.status_code, ms=int((time.monotonic() - t0) * 1000), up=r.status_code < 400)
        p = urllib.parse.urlparse(url)
        if p.scheme == "https":
            host = p.hostname
            with socket.create_connection((host, p.port or 443), timeout=10) as sock:
                with ssl.create_default_context().wrap_socket(sock, server_hostname=host) as tls:
                    cert = tls.getpeercert()
            out["tls_days"] = int((ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()) // 86400)
        out["summary"] = (f"{url}: HTTP {out['status']} in {out['ms']} ms" +
                          (f", TLS certificate valid for {out['tls_days']} more days" if "tls_days" in out else ""))
    except ssl.SSLCertVerificationError as e:
        out.update(up=False, summary=f"{url}: TLS certificate problem: {e.verify_message}")
    except security.SecurityError as e:
        out.update(up=False, summary=f"{url}: not checked ({e})")
    except Exception as e:
        out.update(up=False, summary=f"{url}: DOWN ({type(e).__name__}: {str(e)[:200]})")
    return out


from . import connectors  # noqa: E402,F401  (registers the GitHub, Stripe, Slack, Calendar and coding skills)
from . import documents  # noqa: E402,F401  (make_pdf)
from . import reports  # noqa: E402,F401  (find_report, read_report, find_files)
from . import social  # noqa: E402,F401  (Reddit, Hacker News, X, Facebook/Instagram, Stripe payment links)
from . import agentskills  # noqa: E402,F401  (use_skill, read_skill_file, share_file)
