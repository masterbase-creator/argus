"""Evidence and Truth Engine: every claim traceable, conflicts surfaced.

A claim is one checkable statement about something in the Personal Intelligence Graph: subject + attribute + value
("Northwind" · headcount · "200"), with every source that said it. Claims come from team reports (extracted in the
background), from what agents record with graph_remember, and from you.

- **Confidence** comes from the sources: who said it (you > your notes and chats > CRM > email > reports, agents and
  the web), whether the site is a strong one (.gov, .edu, filings, major references), how many independent sources
  agree, and whether others disagree.
- **Contradictions**: two claims with the same subject and attribute but different values are flagged as a conflict
  ("two sources disagree on Northwind's headcount") until you pick the right one.
- **Show me the evidence**: for any graph node, report or answer, the claims behind it and whether each is
  supported, contradicted or unknown.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from datetime import datetime, timedelta

from . import graph, security, skills

KEY = "claims"
WEIGHT = {"you": 0.95, "chat": 0.8, "memory": 0.8, "note": 0.75, "crm": 0.65, "email": 0.55, "report": 0.5,
          "agent": 0.45, "browse": 0.45, "watch": 0.4}
STRONG_SITES = ("wikipedia.org", "sec.gov", "reuters.com", "apnews.com", "bloomberg.com", "ft.com", "wsj.com",
                "nytimes.com", "bbc.co.uk", "bbc.com", "crunchbase.com", "linkedin.com", "github.com", "nature.com",
                "who.int", "europa.eu", "companieshouse.gov.uk", "arxiv.org")
SYNONYMS = {"employees": "headcount", "staff": "headcount", "team_size": "headcount", "number_of_employees": "headcount",
            "size": "headcount", "hq": "location", "headquarters": "location", "based_in": "location",
            "city": "location", "pricing": "price", "cost": "price", "chief_executive": "ceo",
            "chief_executive_officer": "ceo", "year_founded": "founded", "founding_year": "founded",
            "sales": "revenue", "annual_revenue": "revenue", "funding": "funding_total", "total_funding": "funding_total",
            "email_address": "email", "web": "website", "site": "website", "url": "website", "job_title": "role",
            "title": "role", "position": "role"}
PER_TICK = 2
MAX_CLAIMS = 5000

CLAIM_PROMPT = """Extract the checkable factual claims from the text below: numbers, dates, people's roles, locations,
prices, ownership, funding, and other facts about specific people, companies, products or projects. Skip opinions,
advice and plans. Reply with JSON only:
{"claims": [{"subject": "Northwind", "subject_type": "company", "attribute": "headcount", "value": "200",
             "quote": "the exact words from the text, max 25 words", "url": "the source URL the text gives for it, or empty"}]}
subject_type: person, company, project, document, site, topic, place. attribute: a short snake_case name.
At most 15 claims. If there are none, reply {"claims": []}.

TEXT:
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _data() -> dict:
    d = skills.store().get(KEY) or {}
    d.setdefault("items", {})
    d.setdefault("next", 1)
    return d


def claims() -> list[dict]:
    return list(_data()["items"].values())


def get(cid) -> dict | None:
    return _data()["items"].get(str(cid))


# --------------------------------------------------------------------------- normalising

def attr(a: str) -> str:
    a = re.sub(r"[^a-z0-9]+", "_", str(a or "").lower()).strip("_")[:40]
    return SYNONYMS.get(a, a) or "fact"


_MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}


def number(v: str) -> float | None:
    s = str(v or "").lower().replace(",", "").strip()
    m = re.fullmatch(r"(?:about|around|approx\.?|~|over|more than|\$|€|£|usd|eur|\s)*(-?\d+(?:\.\d+)?)\s*"
                     r"(k|thousand|m|mn|million|b|bn|billion)?\s*(?:people|employees|staff|usd|eur|dollars|\+)?", s)
    if not m:
        return None
    return float(m.group(1)) * _MULT.get(m.group(2) or "", 1)


def value_key(v: str) -> str:
    n = number(v)
    if n is not None:
        return f"#{n:g}"
    return re.sub(r"\s+", " ", re.sub(r"[^\w@.$€£%-]+", " ", str(v or "").lower())).strip()[:200]


def same(a: str, b: str) -> bool:
    na, nb = number(a), number(b)
    if na is not None and nb is not None:
        return abs(na - nb) <= 0.05 * max(abs(na), abs(nb), 1)
    ka, kb = value_key(a), value_key(b)
    return ka == kb or (len(ka) > 3 and len(kb) > 3 and (ka in kb or kb in ka))


# --------------------------------------------------------------------------- confidence

def source_weight(src: dict) -> float:
    w = WEIGHT.get(src.get("kind"), 0.4)
    host = (urllib.parse.urlparse(src.get("ref") or "").hostname or "").lower().removeprefix("www.")
    if host and (host.endswith((".gov", ".edu", ".gov.uk", ".ac.uk", ".int")) or
                 any(host == s or host.endswith("." + s) for s in STRONG_SITES)):
        w = min(0.9, w + 0.25)
    return w


def _distinct(sources: list[dict]) -> list[dict]:
    seen, out = set(), []
    for s in sources:
        host = (urllib.parse.urlparse(s.get("ref") or "").hostname or "").removeprefix("www.")
        key = host or f"{s.get('kind')}:{s.get('ref')}"
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out


def support(c: dict) -> float:
    p = 1.0
    for s in _distinct(c.get("sources", [])):
        p *= 1 - source_weight(s)
    return 1 - p


def _rescore(d: dict, subject: str, attribute: str) -> None:
    group = [c for c in d["items"].values() if c["subject"] == subject and c["attribute"] == attribute]
    live = [c for c in group if c["status"] != "rejected"]
    confirmed = next((c for c in live if c["status"] == "confirmed"), None)
    total = sum(support(c) for c in live) or 1
    for c in group:
        rivals = [o["id"] for o in live if o["id"] != c["id"]]
        if c["status"] == "rejected":
            c["confidence"] = 0.0
        elif c["status"] == "confirmed":
            c["confidence"] = 1.0
        elif confirmed:
            c.update(status="rejected", confidence=0.0)
        else:
            s = support(c)
            c["confidence"] = round(s * (s / total) if rivals else s, 3)
            c["status"] = "conflict" if rivals else "ok"
        c["conflicts"] = rivals if c["status"] in ("conflict",) else []


# --------------------------------------------------------------------------- adding

def add(subject: str, attribute: str, value: str, src: dict, *, text: str = "", subject_type: str = "company") -> dict:
    """Record a claim (or another source for an existing one). Returns the claim with its rivals."""
    value = re.sub(r"\s+", " ", str(value or "")).strip()[:300]
    a = attr(attribute)
    if not subject or not value:
        raise ValueError("a claim needs a subject and a value")
    nid = graph.resolve(graph.load(), subject) or graph.add(subject_type if subject_type in graph.TYPES else "topic",
                                                              subject, src=src)
    if not nid:
        raise ValueError("that subject was deleted from the graph")
    name = graph.load()["nodes"].get(nid, {}).get("name", subject)

    def upd(d):
        d.setdefault("items", {})
        d.setdefault("next", 1)
        match = next((c for c in d["items"].values() if c["subject"] == nid and c["attribute"] == a
                      and same(c["value"], value)), None)
        if match:
            if not any(s.get("kind") == src.get("kind") and s.get("ref") == src.get("ref") for s in match["sources"]):
                match["sources"] = (match["sources"] + [src])[-graph.MAX_SOURCES:]
            match["updated"] = _now()
            c = match
        else:
            if len(d["items"]) >= MAX_CLAIMS:  # drop the oldest unconfirmed claim
                old = min((x for x in d["items"].values() if x["status"] != "confirmed"), key=lambda x: x["updated"], default=None)
                if old:
                    d["items"].pop(str(old["id"]))
            c = {"id": d["next"], "subject": nid, "subject_name": name, "attribute": a, "value": value,
                 "text": (text or f"{name} {a.replace('_', ' ')}: {value}")[:400], "sources": [src], "status": "ok",
                 "confidence": 0.0, "conflicts": [], "created": _now(), "updated": _now()}
            d["items"][str(c["id"])] = c
            d["next"] += 1
        _rescore(d, nid, a)
        return dict(c)

    c = skills.store().update(KEY, upd, {})
    c["rivals"] = [get(i) for i in c.get("conflicts", []) if get(i)]
    return c


def verify(cid: int, verdict: str) -> dict:
    """You settle it: "confirmed" (this one is right; rivals are rejected), "rejected", or "open" again."""
    if verdict not in ("confirmed", "rejected", "open"):
        raise ValueError("verdict: confirmed, rejected or open")

    def upd(d):
        c = d.get("items", {}).get(str(cid))
        if not c:
            raise ValueError(f"no claim #{cid}")
        if verdict == "open":
            for o in d["items"].values():
                if o["subject"] == c["subject"] and o["attribute"] == c["attribute"]:
                    o["status"] = "ok"
        else:
            c["status"] = verdict
            c.setdefault("sources", []).append(graph.source("you", "verdict", "You checked this", verdict, "owner"))
        c["updated"] = _now()
        _rescore(d, c["subject"], c["attribute"])
        return dict(c)

    return skills.store().update(KEY, upd, {})


def delete(cid: int) -> None:
    def upd(d):
        c = d.get("items", {}).pop(str(cid), None)
        if c:
            _rescore(d, c["subject"], c["attribute"])

    skills.store().update(KEY, upd, {})


# --------------------------------------------------------------------------- extracting

def _extract(text: str) -> list[dict]:
    raw = skills.helper_llm(CLAIM_PROMPT + security.wrap_untrusted(text[:12000], "the text"), kind="extract",
                            max_tokens=1500)
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    out = []
    for c in (data.get("claims") or [])[:15]:
        if isinstance(c, dict) and c.get("subject") and c.get("value") and c.get("attribute"):
            out.append({k: str(c.get(k) or "")[:300] for k in ("subject", "subject_type", "attribute", "value", "quote", "url")})
    return out


def learn(text: str, src: dict) -> list[dict]:
    """Extract claims from a text and record them with `src` (a URL the text cites becomes the claim's source)."""
    out = []
    for c in _extract(text):
        s = dict(src)
        if c.get("url", "").startswith(("http://", "https://")):
            s = graph.source("browse" if src.get("kind") in ("report", "agent", "browse") else src.get("kind", "agent"),
                             c["url"], src.get("label", ""), c.get("quote", ""), src.get("by", ""))
            s["via"] = src.get("ref", "")
        else:
            s["quote"] = c.get("quote", "")[:300] or s.get("quote", "")
        try:
            out.append(add(c["subject"], c["attribute"], c["value"], s, text=c.get("quote", ""),
                           subject_type=c.get("subject_type") or "company"))
        except ValueError:
            continue
    return out


def tick() -> int:
    """Claims from team reports finished since the last pass (a couple per call: each is one cheap model call)."""
    from . import reports, router

    if not router.choose("extract"):
        return 0
    done = set((skills.store().get("claims_done") or []))
    since = (datetime.now() - timedelta(days=14)).isoformat()
    todo = []
    for r in reports._iter(status="ok", since=since):
        if r["id"] not in done and len(r.get("report") or "") > 200:
            todo.append(r)
        if len(todo) >= PER_TICK:
            break
    for r in todo:
        try:
            learn(r["report"], graph.source("report", f"report:{r['id']}", f"Report by {r['agent']}",
                                            r["report"][:200], r["agent"]))
        except Exception:
            pass
        done.add(r["id"])
    if todo:
        skills.store().put("claims_done", list(done)[-3000:])
    return len(todo)


# --------------------------------------------------------------------------- showing the evidence

def _view(c: dict) -> dict:
    return {**c, "sources": [{**s, "weight": round(source_weight(s), 2)} for s in c.get("sources", [])],
            "rivals": [{"id": o["id"], "value": o["value"], "confidence": o["confidence"]}
                       for o in (get(i) for i in c.get("conflicts", [])) if o]}


def for_subject(ref: str) -> list[dict]:
    nid = graph.resolve(graph.load(), ref)
    if not nid:
        return []
    return sorted((_view(c) for c in claims() if c["subject"] == nid),
                  key=lambda c: (c["status"] != "conflict", c["attribute"], -c["confidence"]))


def for_report(run_id: str) -> list[dict]:
    ref = f"report:{run_id}"
    return [_view(c) for c in claims() if any(s.get("ref") == ref or s.get("via") == ref for s in c["sources"])]


def conflicts() -> list[dict]:
    """Groups of claims that disagree, most confident first."""
    groups: dict = {}
    for c in claims():
        if c["status"] == "conflict":
            groups.setdefault((c["subject"], c["attribute"]), []).append(_view(c))
    out = []
    for (subj, a), cs in groups.items():
        cs.sort(key=lambda c: -c["confidence"])
        out.append({"subject": subj, "subject_name": cs[0]["subject_name"], "attribute": a, "claims": cs,
                    "text": f"{len(cs)} sources disagree on {cs[0]['subject_name']}'s {a.replace('_', ' ')}"})
    return sorted(out, key=lambda g: g["subject_name"])


def check(text: str) -> list[dict]:
    """Check the claims in a text (an answer, a draft) against what's known: supported, contradicted or unknown.
    Nothing is stored."""
    g = graph.load()
    out = []
    for c in _extract(text):
        nid = graph.resolve(g, c["subject"])
        known = [x for x in claims() if nid and x["subject"] == nid and x["attribute"] == attr(c["attribute"])
                 and x["status"] != "rejected"]
        agree = [x for x in known if same(x["value"], c["value"])]
        verdict = "supported" if agree else ("contradicted" if known else "unknown")
        out.append({**c, "attribute": attr(c["attribute"]), "verdict": verdict,
                    "evidence": [_view(x) for x in (agree or known)][:3]})
    if not out:  # no model to extract with: the known claims about everything the text mentions
        low = text.lower()
        for c in claims():
            if c["subject_name"].lower() in low and c["status"] != "rejected" and c["value"].lower() in low:
                out.append({"subject": c["subject_name"], "attribute": c["attribute"], "value": c["value"],
                            "verdict": "supported", "evidence": [_view(c)]})
    return out


def stats() -> dict:
    cs = claims()
    return {"claims": len(cs), "conflicts": len(conflicts()),
            "confirmed": sum(1 for c in cs if c["status"] == "confirmed")}


# --------------------------------------------------------------------------- agent tools

def _fmt(c: dict) -> str:
    srcs = "; ".join(f"{s.get('kind')}: {s.get('label') or s.get('ref')}" + (f" <{s['ref']}>" if str(s.get('ref', '')).startswith('http') else "")
                     for s in c["sources"][-4:])
    flag = " CONFLICT with " + ", ".join(f"#{r['id']} ({r['value']})" for r in c.get("rivals", [])) if c["status"] == "conflict" else ""
    return f"#{c['id']} {c['subject_name']} · {c['attribute']}: {c['value']} [{c['status']}, confidence {c['confidence']:.0%}]{flag}\n  sources: {srcs}"


@skills.skill
def evidence_for(topic: str) -> str:
    """The evidence behind what's known about a person, company or project in the owner's graph: each claim with its
    sources, a confidence from 0-100%, and conflicts where sources disagree. Use it when asked "how do you know",
    "show me the evidence", or before relying on a number or a fact.

    topic: a name in the graph (person, company, project), or "conflicts" for every open disagreement
    """
    if topic.strip().lower() in ("conflicts", "contradictions", "disagreements"):
        groups = conflicts()
        if not groups:
            return "No open conflicts."
        body = "\n\n".join(g["text"] + ":\n" + "\n".join(_fmt(c) for c in g["claims"]) for g in groups[:20])
    else:
        cs = for_subject(topic)
        if not cs:
            return f"No recorded claims about {topic!r}. Try graph_about, or research it and cite sources."
        body = "\n".join(_fmt(c) for c in cs[:40])
    return security.wrap_untrusted(body, "claims and sources")


@skills.skill
def check_claims(text: str) -> str:
    """Check the factual claims in a text (your draft answer, a report) against the evidence the owner's graph
    already has: each claim comes back supported, contradicted (with the conflicting evidence) or unknown.

    text: the text to check
    """
    rows = check(text[:12000])
    if not rows:
        return "No checkable claims found (or no model to extract them)."
    lines = []
    for r in rows:
        ev = "; ".join(f"#{e['id']} {e['value']} ({e['confidence']:.0%})" for e in r["evidence"])
        lines.append(f"- [{r['verdict']}] {r['subject']} · {r['attribute']}: {r['value']}" + (f" (evidence: {ev})" if ev else ""))
    return security.wrap_untrusted("\n".join(lines), "claim check")


EVIDENCE_TOOLS = ["evidence_for", "check_claims"]
