"""Which tool a request is for, and its arguments, with no model.

An *intent* is a tool plus example sentences and the type of each argument. Intents come from three places:

1. Argus's own tools (BUILTIN below).
2. Connected apps (MCP servers). A server can describe its tools for Argus in the tool's `_meta["argus/intent"]`:
   ``{"examples": ["make an invoice for Acme 10 hours at 50"], "slots": {"client": "name", "lines": "items"}}``.
   Without that, the tool's name, title and description are the example and argument types are read from the
   argument names. An app that describes its tools this way is usable offline in every language its examples cover.
3. What you taught it: a request the AI answered with one tool call is kept as an example for that tool, so the
   next time it is understood without the AI.

Matching compares *concepts* (text.py), not words, so an English example matches Bangla and Banglish requests, word
order doesn't matter, and small typos are forgiven. Values (dates, periods, money, line items, names, emails) are read
by values.py and fitted to the tool's arguments.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date

from . import values as V
from .text import STOP, Token, concept_bag, concepts_of, similarity, tokenize

# Argument types the engine fills.
SLOT_TYPES = ("date", "period", "from", "to", "money", "amount", "currency", "name", "email", "items", "number", "text")

CONFIDENT = 0.62   # run without asking which tool
MARGIN = 0.08      # ... and this far ahead of the next tool
POSSIBLE = 0.55    # good enough to run when there is no AI to ask (offline)


@dataclass
class Intent:
    tool: str
    examples: list[str]
    slots: dict[str, str] = field(default_factory=dict)      # argument -> type
    required: list[str] = field(default_factory=list)
    defaults: dict = field(default_factory=dict)
    enums: dict[str, list] = field(default_factory=dict)     # argument -> allowed values (from the schema)
    title: str = ""
    source: str = "builtin"                                  # builtin | app | learned
    explicit: set = field(default_factory=set)               # arguments whose type the tool stated (not guessed)


@dataclass
class Understood:
    tool: str
    args: dict
    score: float
    missing: list[str]
    intent: Intent
    found: dict = field(default_factory=dict)  # what was read, for explaining

    @property
    def complete(self) -> bool:
        return not self.missing


# ----------------------------------------------------------------------------------------- built-in intents
BUILTIN: list[Intent] = [
    Intent("remember", ["remember that my office opens at 9", "note that rahim prefers email", "মনে রাখো", "mone rakho"],
           {"fact": "text"}, ["fact"]),
    Intent("recall", ["what do you remember about rahim", "what did i tell you about pricing"], {"query": "text"}),
    Intent("search_my_notes", ["search my notes for pricing", "find in my notes", "আমার নোটে খোঁজো"], {"query": "text"}, ["query"]),
    Intent("get_datetime", ["what time is it", "what's the date today", "আজ কত তারিখ", "koyta baje"]),
    Intent("crm_add_lead", ["add a lead called Sara from Acme", "new lead Rahim at Beta Ltd rahim@beta.com", "নতুন লিড যোগ করো"],
           {"name": "name", "email": "email"}, ["name"]),
    Intent("crm_find", ["show my leads", "find leads at acme", "লিড দেখাও"], {"query": "name"}),
    Intent("check_inbox", ["check my inbox", "any new emails", "show my email", "ইমেইল দেখাও"]),
    Intent("calendar_agenda", ["what's on my calendar", "my meetings this week", "show my agenda", "আজকের মিটিং"]),
    Intent("briefing", ["give me my briefing", "daily briefing", "what should i know today"]),
    Intent("team_reports", ["what did the team do today", "show team reports"]),
    Intent("find_report", ["find the report about pricing", "show reports about competitors"], {"query": "text"}),
    Intent("goal_status", ["how are my goals going", "goal status", "show my goals"]),
    Intent("stripe_summary", ["stripe summary", "how much did we make on stripe", "stripe sales last 30 days"]),
    Intent("stripe_invoices", ["stripe invoices", "unpaid stripe invoices"]),
]


# -------------------------------------------------------------------------------------------- from schemas
_NAME_HINTS = [
    (re.compile(r"(^|_)(due|deadline|date|day|when|on)($|_)|date$|Date$|^as_?of$|^asOf$"), "date"),
    (re.compile(r"^(from|start|start_?date|since|date_?from)$", re.I), "from"),
    (re.compile(r"^(to|end|end_?date|until|date_?to)$", re.I), "to"),
    (re.compile(r"^(period|range|preset|timeframe)$", re.I), "period"),
    (re.compile(r"(amount|total|price|rate|value|cost|sum)", re.I), "money"),
    (re.compile(r"^currency$", re.I), "currency"),
    (re.compile(r"^(client|customer|contact|supplier|vendor|name|who|person|company|lead|payee|recipient)$", re.I), "name"),
    (re.compile(r"email", re.I), "email"),
    (re.compile(r"^(items|lines|line_?items|products)$", re.I), "items"),
    (re.compile(r"^(quantity|qty|count|limit|days|number|n)$", re.I), "number"),
    (re.compile(r"^(text|description|note|notes|title|subject|body|query|q|message|content|what|fact|task)$", re.I), "text"),
]


def slot_type_for(name: str, schema: dict) -> str | None:
    if isinstance(schema, dict) and schema.get("type") == "array":
        return "items" if re.search(r"item|line|product", name, re.I) else None
    for rx, typ in _NAME_HINTS:
        if rx.search(name):
            if typ == "money" and isinstance(schema, dict) and schema.get("type") == "integer" and re.search(r"cents|minor", name + str(schema.get("description", "")), re.I):
                return "money"
            return typ
    return None


def intent_from_tool(tool: str, title: str, description: str, schema: dict, meta: dict | None = None) -> Intent:
    """An intent for a tool from its own description, refined by `_meta["argus/intent"]` when the app gives one."""
    meta = meta or {}
    props = (schema or {}).get("properties") or {}
    slots = {p: t for p, s in props.items() if (t := slot_type_for(p, s))}
    slots.update({k: v for k, v in (meta.get("slots") or {}).items() if v in SLOT_TYPES})
    enums = {p: s["enum"] for p, s in props.items() if isinstance(s, dict) and isinstance(s.get("enum"), list)}
    plain = re.sub(r"[_.\-]+", " ", tool.split("__")[-1])
    first = (description or "").split(".")[0][:200]
    examples = [e for e in (meta.get("examples") or []) if isinstance(e, str)] or [f"{title or plain} {first}".strip()]
    return Intent(tool, examples, slots, list((schema or {}).get("required") or []), dict(meta.get("defaults") or {}),
                  enums, title or plain, "app", set((meta.get("slots") or {}).keys()))


# ---------------------------------------------------------------------------------------------- the engine
def _strip_placeholders(example: str) -> str:
    return re.sub(r"\{[^}]*\}", " ", example)


@dataclass
class _Read:
    tokens: list[Token]
    dates: list[V.Found]
    periods: list[V.Found]
    money: list[V.Found]
    emails: list[V.Found]
    used: set[int]


def _read(text: str, today: str, day_first: bool) -> _Read:
    tokens = tokenize(text)
    periods = V.read_periods(tokens, today, day_first)
    pspans = {i for p in periods for i in range(p.start, p.end)}
    dates = [d for d in V.read_dates(tokens, today, day_first) if d.start not in pspans]
    money = V.read_money(tokens)
    emails = V.read_emails(tokens)
    used = set(pspans)
    for f in dates + money + emails:
        used.update(range(f.start, f.end))
    return _Read(tokens, dates, periods, money, emails, used)


class Engine:
    def __init__(self, intents: list[Intent]):
        self.intents = intents
        self._bags = [[concept_bag(tokenize(_strip_placeholders(e)), example=True) for e in it.examples] for it in intents]

    # ------------------------------------------------------------------ ranking
    def rank(self, text: str, today: str | None = None, day_first: bool = True) -> list[Understood]:
        today = today or date.today().isoformat()
        r = _read(text, today, day_first)
        # Values aren't what a request is *about*: drop them before comparing with the examples.
        content = [t for i, t in enumerate(r.tokens) if i not in r.used]
        bag = concept_bag(content)
        out = []
        for it, bags in zip(self.intents, self._bags):
            sim = max((similarity(bag, b) for b in bags), default=0.0)
            if sim <= 0:
                continue
            if it.source == "learned":
                sim = min(1.0, sim + 0.05)
            u = self._fill(it, r, text, today)
            score = sim + (0.06 if not u.missing else -0.03 * len(u.missing)) - _unused_penalty(it, r)
            out.append(Understood(it.tool, u.args, round(score, 3), u.missing, it, u.found))
        # One tool may have several intents (built-in + learned): keep its best.
        best: dict[str, Understood] = {}
        for u in sorted(out, key=lambda x: -x.score):
            best.setdefault(u.tool, u)
        return sorted(best.values(), key=lambda x: -x.score)

    def understand(self, text: str, today: str | None = None, day_first: bool = True, threshold: float = CONFIDENT) -> Understood | None:
        ranked = self.rank(text, today, day_first)
        if not ranked or ranked[0].score < threshold:
            return None
        if len(ranked) > 1 and ranked[0].score - ranked[1].score < MARGIN:
            return None
        return ranked[0]

    # ------------------------------------------------------------------ arguments
    def _fill(self, it: Intent, r: _Read, text: str, today: str) -> Understood:
        args: dict = dict(it.defaults)
        found: dict = {}
        taken = set(r.used)
        types = it.slots

        period = r.periods[0].value if r.periods else None
        if period:
            found["period"] = period.label
            for arg, typ in types.items():
                if typ == "period":
                    allowed = it.enums.get(arg)
                    if period.preset and (not allowed or period.preset in allowed):
                        args[arg] = period.preset
                    elif not any(t in ("from", "to") for t in types.values()):
                        args[arg] = f"{period.start}..{period.end}"
                elif typ == "from":
                    args[arg] = period.start
                elif typ == "to":
                    args[arg] = period.end
            # A tool given from/to alongside a preset should use the dates when the preset doesn't fit.
            if any(t == "period" for t in types.values()) and not period.preset:
                for arg, typ in types.items():
                    if typ == "period" and arg in args and ".." not in str(args[arg]):
                        args.pop(arg, None)

        date_args = [a for a, t in types.items() if t == "date"]
        day_list = list(r.dates)
        if not day_list and r.periods and not any(t in ("period", "from", "to") for t in types.values()):
            p = r.periods[0]  # "yesterday", "today": a one-day period is a date to a tool that takes a date
            if p.value.start == p.value.end:
                day_list = [V.Found("date", p.value.start, p.start, p.end)]
        for arg, d in zip(date_args, day_list):
            args[arg] = d.value
            found[arg] = d.value

        items_arg = next((a for a, t in types.items() if t == "items"), None)
        names = V.read_names(r.tokens, taken)
        name_args = [a for a, t in types.items() if t == "name"]
        if name_args and not names:
            names = _capitalised(r.tokens, taken)
        for arg, nm in zip(name_args, names):
            args[arg] = nm.value
            found[arg] = nm.value
            taken.update(range(nm.start, nm.end))

        if items_arg:
            # Lines are what's left once the command words, the name and the dates are taken out.
            span = [i for i in range(len(r.tokens)) if i not in taken or any(m.start <= i < m.end for m in r.money)]
            if span:
                sub = [r.tokens[i] for i in span]
                lines = V.read_line_items(sub, 0, len(sub))
                lines = [ln for ln in lines if _meaningful(ln["description"])] or lines
                for ln in lines:
                    ln["description"] = _clean_description(ln["description"])
                if lines:
                    args[items_arg] = lines
                    found[items_arg] = lines
                    taken.update(span)  # numbers in the lines are spent: not also a tax rate or a count
        money_args = [a for a, t in types.items() if t in ("money", "amount")]
        if money_args and not items_arg:
            amounts = r.money or [V.Found("money", {"amount": n, "currency": ""}, i, j) for n, i, j in _plain_numbers(r.tokens, taken)]
            for arg, m in zip(money_args, amounts):
                args[arg] = m.value["amount"]
                found[arg] = m.value["amount"]
                taken.update(range(m.start, m.end))
        cur_arg = next((a for a, t in types.items() if t == "currency"), None)
        if cur_arg and r.money and r.money[0].value.get("currency"):
            args[cur_arg] = r.money[0].value["currency"]
        for arg, e in zip([a for a, t in types.items() if t == "email"], r.emails):
            args[arg] = e.value
        num_args = [a for a, t in types.items() if t == "number"]
        for arg, (n, i, j) in zip(num_args, _plain_numbers(r.tokens, taken)):
            args[arg] = int(n) if float(n).is_integer() else n
            taken.update(range(i, j))
        # Choices named in the request: "unpaid invoices" -> status "unpaid", "vs last year" -> compare "last-year".
        words = {t.text for i, t in enumerate(r.tokens)}
        for arg, allowed in it.enums.items():
            if arg in args or types.get(arg) == "period":
                continue
            for v in allowed:
                parts = [p for p in re.split(r"[-_ ]+", str(v).lower()) if p]
                if parts and all(p in words for p in parts):
                    args[arg] = v
                    break
        # Free text only where the tool said so (or must have it): leftover words are rarely a good "notes".
        text_arg = next((a for a, t in types.items() if t == "text" and (it.source != "app" or a in it.explicit or a in it.required)), None)
        if text_arg and text_arg not in args:
            rest = _free_text(r.tokens, taken)
            if rest:
                args[text_arg] = rest
        missing = [a for a in it.required if a not in args]
        return Understood(it.tool, args, 0.0, missing, it, found)

    def fill_missing(self, u: Understood, reply: str, today: str | None = None, day_first: bool = True) -> Understood:
        """A follow-up answer ("Acme", "next friday", "500") fills the first argument still missing."""
        if not u.missing:
            return u
        arg = u.missing[0]
        typ = u.intent.slots.get(arg, "text")
        r = _read(reply, today or date.today().isoformat(), day_first)
        value = None
        if typ == "date" and r.dates:
            value = r.dates[0].value
        elif typ in ("from", "to") and r.periods:
            value = r.periods[0].value.start if typ == "from" else r.periods[0].value.end
        elif typ == "period" and r.periods:
            value = r.periods[0].value.preset or f"{r.periods[0].value.start}..{r.periods[0].value.end}"
        elif typ in ("money", "amount"):
            nums = r.money or [V.Found("money", {"amount": n}, i, j) for n, i, j in _plain_numbers(r.tokens, set())]
            value = nums[0].value["amount"] if nums else None
        elif typ == "number":
            nums = _plain_numbers(r.tokens, set())
            value = nums[0][0] if nums else None
        elif typ == "items":
            value = V.read_line_items(r.tokens, 0, len(r.tokens)) or None
        elif typ == "email" and r.emails:
            value = r.emails[0].value
        else:
            value = reply.strip() or None
        args = dict(u.args)
        if value is not None:
            args[arg] = value
        missing = [a for a in u.intent.required if a not in args]
        return Understood(u.tool, args, u.score, missing, u.intent, u.found)


def _unused_penalty(it: Intent, r: _Read) -> float:
    """Values a tool can't take are a sign it's the wrong tool: "invoice Acme 10 hours at 50 due friday" is not a list."""
    kinds = set(it.slots.values())
    p = 0.0
    numbers = any(any(c.isdigit() for c in t.text) for i, t in enumerate(r.tokens) if i not in r.used) or r.money
    if numbers and not kinds & {"items", "money", "amount", "number"}:
        p += 0.08
    if r.dates and not kinds & {"date", "from", "to", "period"}:
        p += 0.05
    return p


def _capitalised(tokens: list[Token], taken: set[int]) -> list[V.Found]:
    """With no cue word, a name is a run of capitalised words that aren't command words: "invoice Acme Ltd 10 hours"."""
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if i not in taken and t.raw[:1].isupper() and t.raw[:1].isascii() and i > 0 and not concepts_of(t.text):
            j = i
            while j < len(tokens) and j not in taken and tokens[j].raw[:1].isupper() and not concepts_of(tokens[j].text) and j - i < 4:
                j += 1
            return [V.Found("name", " ".join(x.raw for x in tokens[i:j]), i, j)]
        i += 1
    return []


def _plain_numbers(tokens: list[Token], taken: set[int]) -> list[tuple[float, int, int]]:
    out, i = [], 0
    while i < len(tokens):
        if i in taken:
            i += 1
            continue
        r = V.read_number(tokens, i)
        if r and any(c.isdigit() for c in tokens[i].text):
            out.append((r[0], i, r[1]))
            i = r[1]
        else:
            i += 1
    return out


_COMMAND = {"create", "show", "send", "change", "delete", "invoice", "quote", "statement"}


def _meaningful(desc: str) -> bool:
    words = [w for w in tokenize(desc) if not concepts_of(w.text) & _COMMAND]
    return bool(words)


def _clean_description(desc: str) -> str:
    words = [w.raw for w in tokenize(desc) if not concepts_of(w.text) & _COMMAND and w.text not in ("due", "net")]
    while words and words[0].lower() in STOP:  # "ke web design" after "Rahim ke": the postposition isn't the item
        words.pop(0)
    return " ".join(words).strip() or desc


_COMMAND_WORDS = {"create", "show", "send", "change", "delete", "reminder", "note", "expense", "invoice", "pay"}
_LEAD = {"that", "about", "for", "to", "me", "please", "i", "my", "on", "of", "the", "a", "an"}


def _free_text(tokens: list[Token], taken: set[int]) -> str:
    """What the request says beyond its command words: "spent 1200 on lunch" -> "lunch"."""
    words = []
    for i, t in enumerate(tokens):
        if i in taken or (concepts_of(t.text) & _COMMAND_WORDS and t.text.isalpha() or concepts_of(t.text) & _COMMAND_WORDS):
            continue
        if not words and t.text in _LEAD:
            continue  # "remember that ...", "search my notes for ..."
        words.append(t.raw)
    return " ".join(words).strip(" ,.")


def as_json(u: Understood) -> str:
    return json.dumps(u.args, ensure_ascii=False)
