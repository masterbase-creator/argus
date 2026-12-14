"""Understanding requests without a model: Argus's offline command engine.

    >>> from argus.understand import engine_for
    >>> u = engine_for(cfg).understand("income summary last month")
    >>> u.tool, u.args
    ('mcp__books__income_summary', {'period': 'last-month', 'from': '2026-11-01', 'to': '2026-11-30'})

The agent (agent.py) asks this first. When it is sure, the tool runs straight away, through the same approvals and
audit log as a model's tool call, so a request works with no AI connected, no internet, and no cost. When it isn't
sure, the model answers as before, and a request the model answered with one tool call is learned for next time.

Modules:
- text.py    normalising, tokens, the concept lexicon (English, Bangla, Banglish), fuzzy matching
- values.py  numbers, money, dates, periods, invoice lines, names, emails
- engine.py  intents, ranking, filling a tool's arguments, follow-up answers
"""

from __future__ import annotations

import json
import time

from .engine import BUILTIN, CONFIDENT, MARGIN, POSSIBLE, Engine, Intent, Understood, intent_from_tool

LEARNED_KEY = "understand_learned"
MAX_LEARNED = 500

__all__ = ["Engine", "Intent", "Understood", "engine_for", "learn", "forget_learned", "learned", "describe",
           "CONFIDENT", "MARGIN", "POSSIBLE"]

_CACHE: dict = {}


def _app_intents() -> list[Intent]:
    from .. import mcpclient

    try:
        cache = mcpclient._store().get(mcpclient.TOOLS_KEY, {}) or {}
    except Exception:  # noqa: BLE001 - no store yet
        return []
    out = []
    for argus_name, (server, tool) in mcpclient.registered().items():
        entry = next((t for t in (cache.get(server) or {}).get("tools", []) if t["name"] == tool), None)
        if entry:
            out.append(intent_from_tool(argus_name, entry.get("title") or "", entry.get("description") or "",
                                        entry.get("input_schema") or {}, entry.get("intent")))
    return out


def learned() -> list[dict]:
    from .. import skills

    try:
        return list(skills.store().get(LEARNED_KEY, []) or [])
    except Exception:  # noqa: BLE001
        return []


def learn(text: str, tool: str) -> None:
    """Keep a request as an example for the tool that answered it. Only the words are kept, not the values."""
    from .. import skills

    text = (text or "").strip()
    if not text or len(text) > 240 or "\n" in text:
        return

    def add(items):
        items[:] = [x for x in items if not (x.get("text") == text and x.get("tool") == tool)]
        items.append({"text": text, "tool": tool, "at": int(time.time())})
        del items[:-MAX_LEARNED]

    skills.store().update(LEARNED_KEY, add, [])
    _CACHE.clear()


def forget_learned(text: str = "", tool: str = "") -> int:
    from .. import skills

    removed = {"n": 0}

    def drop(items):
        keep = [x for x in items if not ((not text or x.get("text") == text) and (not tool or x.get("tool") == tool))]
        removed["n"] = len(items) - len(keep)
        items[:] = keep

    skills.store().update(LEARNED_KEY, drop, [])
    _CACHE.clear()
    return removed["n"]


def engine_for(cfg: dict | None = None) -> Engine:
    """The engine for the tools this agent may use: Argus's own, connected apps', and learned examples."""
    from .. import skills

    enabled = skills.enabled_skills(cfg)
    intents = [i for i in BUILTIN if i.tool in enabled]
    apps = [i for i in _app_intents() if i.tool in enabled]
    intents += apps
    by_tool = {i.tool: i for i in intents}
    for x in learned():
        base = by_tool.get(x.get("tool"))
        if base:
            intents.append(Intent(base.tool, [x["text"]], base.slots, base.required, base.defaults, base.enums, base.title, "learned"))
    key = (tuple(sorted(enabled)), json.dumps([(i.tool, i.examples, i.slots) for i in intents], default=str))
    if _CACHE.get("key") != key:
        _CACHE["key"], _CACHE["engine"] = key, Engine(intents)
    return _CACHE["engine"]


def describe(u: Understood) -> str:
    """One line saying what is about to happen, for the chat and the approval card."""
    label = u.intent.title or u.tool.split("__")[-1].replace("_", " ")
    shown = {k: v for k, v in u.args.items() if not isinstance(v, (list, dict))}
    items = next((v for v in u.args.values() if isinstance(v, list)), None)
    parts = [f"{k}: {v}" for k, v in shown.items()]
    if items:
        parts.append(f"{len(items)} line{'s' if len(items) != 1 else ''}")
    return f"{label[:1].upper()}{label[1:]}" + (f" ({', '.join(parts)})" if parts else "")
