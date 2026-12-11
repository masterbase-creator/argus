"""Usage limits: pause when a subscription's window runs out, and pick up again when it resets.

Claude Pro/Max has a rolling 5-hour window and a weekly cap; ChatGPT plans and API keys have rate limits and
quotas. When a run hits one, Argus:

  1. recognises the message ("usage limit reached", "rate limit", HTTP 429, "quota", ...) and reads the reset
     time from it when it says one ("resets 3pm", "try again in 2 hours", a Unix timestamp, ...);
  2. marks that brain as resting until then (or for a growing back-off when no time is given: 15 min, 30, 1h, 2h,
     up to 5h, checked again at each step);
  3. saves the interrupted work: the task goes back in the queue with what was done so far, and for Claude Code the
     session id too, so the next run continues the same conversation instead of starting over;
  4. uses another connected brain meanwhile if you allowed that (Team settings), otherwise the team waits.

Nothing here talks to a model. It's pattern matching on error text plus a small record in the encrypted store.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .skills import store

LIMIT_RE = re.compile(
    r"usage limit|limit reached|limit has been reached|hit your (usage )?limit|rate[ _-]?limit|too many requests|"
    r"\b429\b|quota|insufficient_quota|usage_limit_reached|out of (credits|usage)|credit balance is too low|"
    r"weekly limit|5-hour limit|session limit|overloaded_error|resource_exhausted", re.I)
BACKOFF = [15, 30, 60, 120, 300]  # minutes, when the message gives no reset time
MAX_WAIT = timedelta(days=8)


# A model's *answer* can mention rate limits in passing; only a short answer that is itself a limit notice counts.
NOTICE_RE = re.compile(r"^\W*(claude ai usage limit reached|you'?ve (hit|reached) your (usage |weekly |session )?limit|"
                       r"(5-hour|weekly|session|usage) limit (reached|hit)|.{0,40}usage limit reached)", re.I)


def is_limit(text: str) -> bool:
    """For error messages from a backend."""
    return bool(text and LIMIT_RE.search(text))


def is_notice(answer: str) -> bool:
    """For a model's final answer: Claude Code prints its limit notice as the answer itself."""
    a = (answer or "").strip()
    return bool(a) and len(a) < 400 and bool(NOTICE_RE.search(a))


def parse_reset(text: str, now: datetime | None = None) -> datetime | None:
    """Best effort: when does this limit end? None if the text doesn't say."""
    now = now or datetime.now()
    t = text or ""
    m = re.search(r"\|\s*(\d{10})\b", t) or re.search(r"reset(?:s|_at|sAt)?\D{0,12}(\d{10})\b", t)
    if m:  # "Claude AI usage limit reached|1760620000" or resets_at=1760620000
        return datetime.fromtimestamp(int(m[1]))
    m = re.search(r"resets?_in_seconds\D{0,5}(\d+)", t) or re.search(r"retry[- ]after\D{0,5}(\d+)\s*(?:s\b|sec|$)", t, re.I)
    if m:
        return now + timedelta(seconds=int(m[1]))
    m = re.search(r"(?:try again|retry|resets?|available again)\s+in\s+((?:\d+\s*(?:days?|hours?|hrs?|minutes?|mins?|seconds?|secs?|d|h|m|s)\b\s*,?\s*(?:and\s*)?)+)", t, re.I)
    if m:
        delta = timedelta()
        for n, unit in re.findall(r"(\d+)\s*([a-z]+)", m[1].lower()):
            n = int(n)
            delta += (timedelta(days=n) if unit.startswith("d") else timedelta(hours=n) if unit.startswith("h")
                      else timedelta(seconds=n) if unit.startswith("s") else timedelta(minutes=n))
        if delta:
            return now + delta
    # "resets 3pm", "resets at 15:30", "resets Oct 20, 9am", "resets Monday 9:00 AM"
    m = re.search(r"resets?(?:\s+at)?\s+(?:on\s+)?((?:[A-Z][a-z]{2,8}\.?\s+\d{1,2},?\s+)?(?:[A-Z][a-z]{2,8}day\s+)?)?"
                  r"(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?", t, re.I)
    if m and (m[3] or m[4]):
        hour, minute = int(m[2]), int(m[3] or 0)
        if m[4]:
            hour = hour % 12 + (12 if m[4].lower().startswith("p") else 0)
        if hour > 23 or minute > 59:
            return None
        day = now
        prefix = (m[1] or "").strip()
        if prefix:
            for fmt in ("%b %d", "%B %d", "%b. %d"):
                try:
                    d = datetime.strptime(re.sub(r",$", "", prefix), fmt)
                    day = now.replace(month=d.month, day=d.day)
                    if day.date() < now.date():
                        day = day.replace(year=now.year + 1)
                    break
                except ValueError:
                    continue
            else:
                names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
                name = prefix.lower().rstrip(",")
                if name in names:
                    day = now + timedelta(days=(names.index(name) - now.weekday()) % 7)
        when = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if when <= now:
            when += timedelta(days=1)
        return when
    return None


# --------------------------------------------------------------------------- per-brain rest periods

def _all() -> dict:
    return store().get("brain_limits", {}) or {}


def resting(model: str | None) -> dict | None:
    """The rest record for a brain, if it is still resting."""
    if not model:
        return None
    rec = _all().get(_family(model))
    if rec and rec.get("until", "") > datetime.now().isoformat(timespec="seconds"):
        return rec
    return None


def _family(model: str) -> str:
    """Limits are per account, not per model: every claude-code/* shares one window, every chatgpt/* another."""
    return model.split("/", 1)[0] if model.startswith(("claude-code", "chatgpt")) else model


def hit(model: str, text: str) -> dict:
    """Record that `model` hit a limit. Returns the rest record (until, reason, strikes)."""
    now = datetime.now()

    def upd(data):
        fam = _family(model)
        prev = data.get(fam) or {}
        reset = parse_reset(text, now)
        strikes = (prev.get("strikes", 0) + 1) if prev and prev.get("until", "") > (now - timedelta(hours=6)).isoformat() else 1
        if reset is None:
            reset = now + timedelta(minutes=BACKOFF[min(strikes, len(BACKOFF)) - 1])
        reset = min(max(reset, now + timedelta(minutes=1)), now + MAX_WAIT)
        rec = {"until": reset.isoformat(timespec="seconds"), "reason": _short(text), "strikes": strikes,
               "since": prev.get("since") if prev.get("until", "") > now.isoformat() else now.isoformat(timespec="seconds"),
               "guessed": parse_reset(text, now) is None}
        data[fam] = rec
        return dict(rec)

    return store().update("brain_limits", upd, {})


def clear(model: str | None = None) -> None:
    def upd(data):
        if model:
            data.pop(_family(model), None)
        else:
            data.clear()

    store().update("brain_limits", upd, {})


def ok(model: str) -> None:
    """A run on this brain worked: forget old strikes."""
    if _family(model) in _all():
        clear(model)


def status() -> list[dict]:
    now = datetime.now().isoformat(timespec="seconds")
    return [{"brain": k, **v} for k, v in _all().items() if v.get("until", "") > now]


def next_reset() -> datetime | None:
    s = status()
    return min((datetime.fromisoformat(r["until"]) for r in s), default=None)


def _short(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    m = LIMIT_RE.search(text)
    if m and len(text) > 240:
        start = max(0, m.start() - 80)
        text = ("…" if start else "") + text[start:start + 220] + "…"
    return text[:240]


def wait_seconds(default: float = 60) -> float:
    nr = next_reset()
    return max(5.0, min(default, (nr - datetime.now()).total_seconds())) if nr else default


def friendly(rec: dict) -> str:
    until = datetime.fromisoformat(rec["until"])
    when = until.strftime("%H:%M") if until.date() == datetime.now().date() else until.strftime("%a %d %b %H:%M")
    return f"usage limit reached, resting until {when}" + (" (estimated; checking again then)" if rec.get("guessed") else "")

