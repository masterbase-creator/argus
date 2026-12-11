"""The Personal Intelligence Graph: one connected picture of the people, companies, projects, documents, sites,
facts and events in your work and life, with where every piece came from.

- **Entities** (nodes) have a type, a name, aliases and properties. Identity is by type + name, any alias, a
  person's email or a company's / site's domain, so the same company found in the CRM, a report and a browsing
  session becomes one node.
- **Relations** (edges) are typed: works_at, knows, about, mentions, visited, part_of, ...
- **Provenance**: every node and edge keeps its sources (chat, email, CRM, note, browsing, report, agent or you),
  with when, who and a short quote. Anything from the web or an agent is marked untrusted.
- **You correct it**: rename, retype, merge, delete, link and unlink on the Graph page. Your edits win: a deleted
  entity is never re-added by a later sync, and a name you set is never overwritten.

It is fed by `sync()` (CRM, memories, notes/knowledge, team reports, browsing sessions, and names mentioned in
your chats), by `learn()` (the helper model extracts entities and relations from text), and by agents through the
`graph_*` tools. Stored encrypted under the store key "graph"; changed only under the store's file lock.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from collections import deque
from datetime import datetime
from pathlib import Path

from . import skills
from .skills import skill

TYPES = ("person", "company", "project", "document", "site", "topic", "fact", "event", "place")
RELATIONS = ("works_at", "knows", "owns", "member_of", "part_of", "about", "mentions", "visited", "wrote",
             "attended", "located_in", "customer_of", "competitor_of", "interested_in", "related_to")
SOURCE_KINDS = ("you", "chat", "email", "crm", "note", "memory", "browse", "report", "agent", "watch")
UNTRUSTED = {"browse", "report", "agent", "email", "crm", "watch"}
ME = "me"
MAX_SOURCES = 12
KEY = "graph"

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


class GraphError(ValueError):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def norm(name: str) -> str:
    s = re.sub(r"[^\w@.]+", " ", str(name or "").lower()).strip()
    s = re.sub(r"\b(inc|llc|ltd|gmbh|corp|corporation|co|the)\b\.?", "", s) if s else s
    return re.sub(r"\s+", " ", s).strip(" .")


def domain(url: str) -> str:
    url = str(url or "").strip()
    if not url or " " in url:
        return ""
    host = urllib.parse.urlparse(url if "//" in url else "//" + url).hostname or ""
    return host.lower().removeprefix("www.") if "." in host else ""


def _clean(s, n=200) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


def _empty() -> dict:
    return {"nodes": {}, "edges": {}, "next": 1, "deleted": [], "synced": {}}


def load() -> dict:
    g = skills.store().get(KEY) or _empty()
    for k, v in _empty().items():
        g.setdefault(k, v)
    return g


def _update(fn):
    def wrap(g):
        for k, v in _empty().items():
            g.setdefault(k, v)
        return fn(g)
    return skills.store().update(KEY, wrap, _empty())


def source(kind: str, ref: str = "", label: str = "", quote: str = "", by: str = "") -> dict:
    kind = kind if kind in SOURCE_KINDS else "agent"
    return {"kind": kind, "ref": _clean(ref, 200), "label": _clean(label, 120), "quote": _clean(quote, 300),
            "by": _clean(by, 40), "at": _now(), "untrusted": kind in UNTRUSTED}


def _add_source(item: dict, src: dict | None) -> None:
    if not src:
        return
    srcs = item.setdefault("sources", [])
    for s in srcs:
        if s.get("kind") == src["kind"] and s.get("ref") == src["ref"] and src["ref"]:
            s["at"] = src["at"]
            return
    srcs.append(src)
    del srcs[:-MAX_SOURCES]


# --------------------------------------------------------------------------- core operations (inside _update)

def _keys(node: dict) -> set[str]:
    t = node["type"]
    out = {f"{t}:{norm(node['name'])}"} | {f"{t}:{norm(a)}" for a in node.get("aliases", [])}
    p = node.get("props", {})
    if p.get("email"):
        out.add(f"email:{p['email'].lower()}")
    if t in ("company", "site") and p.get("domain"):
        out.add(f"{t}-domain:{p['domain']}")
    return {k for k in out if not k.endswith(":")}


def _find(g: dict, type_: str, name: str, props: dict) -> str | None:
    want = _keys({"type": type_, "name": name, "props": props})
    for nid, n in g["nodes"].items():
        if want & _keys(n):
            return nid
    return None


def _upsert(g: dict, type_: str, name: str, props: dict | None = None, src: dict | None = None,
            aliases: list | None = None) -> str | None:
    type_ = type_ if type_ in TYPES else "topic"
    name = _clean(name, 160)
    props = {k: _clean(v, 400) for k, v in (props or {}).items() if v not in (None, "")}
    if type_ in ("company", "site") and props.get("website") and not props.get("domain"):
        props["domain"] = domain(props["website"])
    if props.get("email") and not EMAIL_RE.match(props["email"]):
        props.pop("email")
    if not name:
        return None
    if any(k in g["deleted"] for k in _keys({"type": type_, "name": name, "props": props})):
        return None  # you deleted it: never bring it back
    nid = _find(g, type_, name, props)
    if nid:
        n = g["nodes"][nid]
        for k, v in props.items():
            if k not in n["props"] or not n.get("edited"):
                n["props"][k] = v
        for a in [name, *(aliases or [])]:  # found by email, domain or alias under another name: remember that name
            a = _clean(a, 160)
            if a and type_ != "fact" and norm(a) != norm(n["name"]) and a not in n["aliases"] and len(n["aliases"]) < 20:
                n["aliases"].append(a)
        _add_source(n, src)
        n["updated"] = _now()
        return nid
    nid = ME if type_ == "person" and props.get("is_me") else f"n{g['next']}"
    if nid != ME:
        g["next"] += 1
    g["nodes"][nid] = {"id": nid, "type": type_, "name": name, "aliases": [a for a in (aliases or []) if a][:10],
                       "props": props, "sources": [src] if src else [], "created": _now(), "updated": _now(), "edited": False}
    return nid


def _link(g: dict, a: str | None, rel: str, b: str | None, src: dict | None = None, note: str = "") -> str | None:
    if not a or not b or a == b or a not in g["nodes"] or b not in g["nodes"]:
        return None
    rel = re.sub(r"[^a-z_]", "", str(rel or "related_to").lower().replace(" ", "_"))[:40] or "related_to"
    if f"edge:{a}:{rel}:{b}" in g["deleted"]:
        return None
    eid = f"{a}|{rel}|{b}"
    e = g["edges"].get(eid)
    if not e:
        e = g["edges"][eid] = {"id": eid, "src": a, "rel": rel, "dst": b, "note": "", "sources": [], "created": _now()}
    if note:
        e["note"] = _clean(note, 300)
    _add_source(e, src)
    e["updated"] = _now()
    return eid


def _me(g: dict) -> str:
    if ME not in g["nodes"]:
        name = (skills.personal().profile() or {}).get("name") or "You"
        g["nodes"][ME] = {"id": ME, "type": "person", "name": name, "aliases": ["me", "I"], "props": {"is_me": "yes"},
                          "sources": [source("you", "profile", "Your profile")], "created": _now(), "updated": _now(),
                          "edited": False}
    return ME


# --------------------------------------------------------------------------- public API

def add(type_: str, name: str, props: dict | None = None, src: dict | None = None, aliases: list | None = None) -> str | None:
    return _update(lambda g: _upsert(g, type_, name, props, src, aliases))


def link(a: str, rel: str, b: str, src: dict | None = None, note: str = "") -> str | None:
    return _update(lambda g: _link(g, a, rel, b, src, note))


def add_fact(text: str, about: list[str], src: dict | None = None) -> str | None:
    def go(g):
        fid = _upsert(g, "fact", text, {}, src)
        for a in about:
            _link(g, fid, "about", a, src)
        return fid
    return _update(go)


def resolve(g: dict, ref: str) -> str | None:
    """A node id, or the best match for a name (exact name/alias first, then a unique contains-match)."""
    ref = str(ref or "").strip()
    if ref in g["nodes"]:
        return ref
    if ref.lower() in ("me", "i", "myself", "the owner", "owner", "you"):
        return ME if ME in g["nodes"] else None
    n = norm(ref)
    if not n:
        return None
    exact = [i for i, x in g["nodes"].items() if n == norm(x["name"]) or n in map(norm, x.get("aliases", []))
             or n == x.get("props", {}).get("email", "").lower() or n == x.get("props", {}).get("domain")]
    if exact:
        return max(exact, key=lambda i: (g["nodes"][i]["type"] != "fact", _degree(g, i)))
    part = [i for i, x in g["nodes"].items() if x["type"] != "fact" and n in norm(x["name"])]
    return part[0] if len(part) == 1 else None


def _degree(g: dict, nid: str) -> int:
    return sum(1 for e in g["edges"].values() if nid in (e["src"], e["dst"]))


def search(query: str = "", type_: str = "", limit: int = 50, g: dict | None = None) -> list[dict]:
    g = g or load()
    words = [w for w in norm(query).split() if w]
    deg: dict[str, int] = {}
    for e in g["edges"].values():
        deg[e["src"]] = deg.get(e["src"], 0) + 1
        deg[e["dst"]] = deg.get(e["dst"], 0) + 1
    out = []
    for nid, n in g["nodes"].items():
        if type_ and n["type"] != type_:
            continue
        hay = norm(" ".join([n["name"], *n.get("aliases", []), *map(str, n.get("props", {}).values())]))
        if words and not all(w in hay for w in words):
            continue
        score = deg.get(nid, 0) + (10 if words and norm(n["name"]).startswith(words[0]) else 0)
        out.append((score, n["updated"], {"id": nid, "type": n["type"], "name": n["name"], "links": deg.get(nid, 0),
                                          "updated": n["updated"], "props": n.get("props", {})}))
    out.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [x[2] for x in out[:limit]]


def about(ref: str, g: dict | None = None) -> dict | None:
    g = g or load()
    nid = resolve(g, ref)
    if not nid:
        return None
    n = dict(g["nodes"][nid])
    rels = []
    for e in g["edges"].values():
        if nid in (e["src"], e["dst"]):
            other = e["dst"] if e["src"] == nid else e["src"]
            o = g["nodes"].get(other)
            if o:
                rels.append({"id": e["id"], "rel": e["rel"], "dir": "out" if e["src"] == nid else "in", "other": other,
                             "other_name": o["name"], "other_type": o["type"], "note": e.get("note", ""),
                             "sources": e.get("sources", []), "updated": e.get("updated", "")})
    rels.sort(key=lambda r: r["updated"], reverse=True)
    n["relations"] = rels
    return n


def path(a: str, b: str, max_hops: int = 4) -> list[dict] | None:
    """The shortest chain of relations between two entities: how you know someone, how two things connect."""
    g = load()
    s, t = resolve(g, a), resolve(g, b)
    if not s or not t:
        return None
    adj: dict[str, list] = {}
    for e in g["edges"].values():
        adj.setdefault(e["src"], []).append((e["dst"], e))
        adj.setdefault(e["dst"], []).append((e["src"], e))
    prev: dict[str, tuple] = {s: None}
    q = deque([(s, 0)])
    while q:
        cur, d = q.popleft()
        if cur == t:
            break
        if d >= max_hops:
            continue
        for nxt, e in adj.get(cur, []):
            if nxt not in prev:
                prev[nxt] = (cur, e)
                q.append((nxt, d + 1))
    if t not in prev:
        return []
    steps, cur = [], t
    while prev[cur]:
        p, e = prev[cur]
        steps.append({"from": g["nodes"][p]["name"], "rel": e["rel"], "to": g["nodes"][cur]["name"],
                      "forward": e["src"] == p})
        cur = p
    return list(reversed(steps))


# --------------------------------------------------------------------------- your corrections

def edit(nid: str, name: str | None = None, type_: str | None = None, aliases: list | None = None,
         props: dict | None = None) -> dict:
    def go(g):
        n = g["nodes"].get(nid)
        if not n:
            raise GraphError("no such entity")
        if name is not None and _clean(name, 160):
            if norm(name) != norm(n["name"]) and n["name"] not in n["aliases"] and n["type"] != "fact":
                n["aliases"].append(n["name"])
            n["name"] = _clean(name, 160)
        if type_ is not None:
            if type_ not in TYPES:
                raise GraphError(f"type must be one of {', '.join(TYPES)}")
            n["type"] = type_
        if aliases is not None:
            n["aliases"] = [_clean(a, 160) for a in aliases if _clean(a, 160)][:20]
        if props is not None:
            n["props"] = {_clean(k, 40): _clean(v, 400) for k, v in props.items() if _clean(k, 40) and v not in (None, "")}
        n["edited"] = True
        _add_source(n, source("you", f"edit:{nid}", "You corrected this"))
        n["updated"] = _now()
        return dict(n)
    return _update(go)


def delete(nid: str) -> bool:
    if nid == ME:
        raise GraphError("you can't delete yourself; rename instead")

    def go(g):
        n = g["nodes"].pop(nid, None)
        if not n:
            return False
        g["deleted"] = (g["deleted"] + sorted(_keys(n)))[-5000:]
        g["edges"] = {k: e for k, e in g["edges"].items() if nid not in (e["src"], e["dst"])}
        return True
    return _update(go)


def unlink(eid: str) -> bool:
    def go(g):
        e = g["edges"].pop(eid, None)
        if e:
            g["deleted"] = (g["deleted"] + [f"edge:{e['src']}:{e['rel']}:{e['dst']}"])[-5000:]
        return bool(e)
    return _update(go)


def merge(keep: str, drop: str) -> dict:
    """Fold `drop` into `keep`: its names become aliases, its relations and sources move over."""
    if drop == ME:
        keep, drop = drop, keep

    def go(g):
        k, d = g["nodes"].get(keep), g["nodes"].get(drop)
        if not k or not d or keep == drop:
            raise GraphError("pick two different entities")
        for a in [d["name"], *d.get("aliases", [])]:
            if norm(a) != norm(k["name"]) and a not in k["aliases"]:
                k["aliases"].append(a)
        for key, v in d.get("props", {}).items():
            k["props"].setdefault(key, v)
        for s in d.get("sources", []):
            _add_source(k, s)
        for eid, e in list(g["edges"].items()):
            if drop in (e["src"], e["dst"]):
                del g["edges"][eid]
                a = keep if e["src"] == drop else e["src"]
                b = keep if e["dst"] == drop else e["dst"]
                new = _link(g, a, e["rel"], b, None, e.get("note", ""))
                if new:
                    for s in e.get("sources", []):
                        _add_source(g["edges"][new], s)
        del g["nodes"][drop]
        k["edited"] = True
        k["updated"] = _now()
        return dict(k)
    return _update(go)


def stats(g: dict | None = None) -> dict:
    g = g or load()
    by: dict[str, int] = {}
    for n in g["nodes"].values():
        by[n["type"]] = by.get(n["type"], 0) + 1
    return {"entities": len(g["nodes"]), "relations": len(g["edges"]), "by_type": by,
            "last_sync": g["synced"].get("_at", "")}


def neighbourhood(nid: str, limit: int = 30) -> dict:
    """The entity and its nearest neighbours, for the picture on the Graph page."""
    g = load()
    if nid not in g["nodes"]:
        return {"nodes": [], "edges": []}
    edges = [e for e in g["edges"].values() if nid in (e["src"], e["dst"])][:limit]
    ids = {nid} | {e["src"] for e in edges} | {e["dst"] for e in edges}
    return {"nodes": [{"id": i, "name": g["nodes"][i]["name"], "type": g["nodes"][i]["type"]} for i in ids],
            "edges": [{"src": e["src"], "dst": e["dst"], "rel": e["rel"]} for e in edges]}


# --------------------------------------------------------------------------- feeding the graph

def sync(chats: bool = True) -> dict:
    """Bring in what Argus already knows: CRM, memories, notes, team reports, browsing and chat mentions.

    Incremental and idempotent: each source item is remembered by id + version, so a sync costs little.
    """
    st = skills.store()
    crm = (st.get("crm", {}) or {}).get("leads", [])
    memories = skills.personal().memories()
    kb = skills.personal().kb_sources()
    reports = _recent_reports()
    visits = _browsing()
    convs = _chats() if chats else []
    before = stats()

    def go(g):
        me = _me(g)
        done = g["synced"]
        for lead in crm:
            ver = f"lead:{lead.get('id')}:{lead.get('updated', '')}"
            if ver in done:
                continue
            src = source("crm", f"lead:{lead.get('id')}", f"CRM lead #{lead.get('id')}", lead.get("notes", ""), lead.get("owner", ""))
            co = _upsert(g, "company", lead.get("company", ""), {"website": lead.get("website", "")}, src) if lead.get("company") else None
            pe = _upsert(g, "person", lead.get("name", ""), {"email": lead.get("email", ""), "role": lead.get("role", ""),
                                                             "status": lead.get("status", ""), "crm_id": str(lead.get("id", ""))}, src) \
                if lead.get("name") else None
            _link(g, pe, "works_at", co, src, lead.get("role", ""))
            site = domain(lead.get("website", ""))
            if site:
                _link(g, co or pe, "owns", _upsert(g, "site", site, {"domain": site}, src), src)
            _link(g, me, "interested_in" if lead.get("status") in ("new", "qualified", "contacted") else "knows", pe or co, src)
            done[ver] = 1
        for m in memories:
            ver = f"mem:{m['id']}"
            if ver in done:
                continue
            src = source("memory", ver, "Something you told Argus", m["fact"], m.get("source", ""))
            fid = _upsert(g, "fact", m["fact"], {}, src)
            _link(g, fid, "about", me, src)
            for other in _mentions(g, m["fact"], skip={me, fid}):
                _link(g, fid, "mentions", other, src)
            done[ver] = 1
        for name, chunks in kb.items():
            ver = f"kb:{name}:{chunks}"
            if ver in done:
                continue
            src = source("note", f"kb:{name}", "Your notes and knowledge")
            did = _upsert(g, "document", Path(name).name or name, {"path": name, "chunks": str(chunks)}, src)
            _link(g, me, "owns", did, src)
            done[ver] = 1
        for r in reports:
            ver = f"report:{r['id']}"
            if ver in done:
                continue
            title = r.get("title") or (r.get("report") or "").split("\n")[0][:80] or f"{r.get('agent')} report"
            src = source("report", r["id"], f"{r.get('agent')} report", (r.get("report") or "")[:300], r.get("agent", ""))
            ev = _upsert(g, "event", f"{title} ({(r.get('started') or '')[:10]})",
                         {"agent": r.get("agent", ""), "date": (r.get("started") or "")[:10], "run_id": r["id"]}, src)
            for other in _mentions(g, r.get("report") or "", skip={me, ev}):
                _link(g, ev, "mentions", other, src)
            done[ver] = 1
        for v in visits:
            ver = f"visit:{v['session']}:{v['domain']}"
            if ver in done:
                continue
            src = source("browse", f"bip:{v['session']}", f"Browser session {v['session']}", v.get("url", ""), v.get("agent", ""))
            sid = _upsert(g, "site", v["domain"], {"domain": v["domain"], "last_url": v.get("url", "")}, src)
            who = me if v.get("agent") in ("owner", "", None) else _upsert(g, "person", _agent_title(v["agent"]),
                                                                        {"teammate": v["agent"]}, src)
            _link(g, who, "visited", sid, src)
            done[ver] = 1
        for c in convs:
            ver = f"chat:{c['id']}:{c['updated']}"
            if ver in done:
                continue
            src = source("chat", f"conv:{c['id']}", c.get("title") or "A chat", c["text"][:300], "owner")
            for other in _mentions(g, c["text"], skip={me}):
                _link(g, me, "mentions", other, src, f"in \"{_clean(c.get('title'), 80)}\"")
            done[ver] = 1
        if len(done) > 20000:  # keep the bookkeeping bounded
            for k in list(done)[: len(done) - 20000]:
                done.pop(k, None)
        done["_at"] = _now()
        return None

    _update(go)
    after = stats()
    return {**after, "added_entities": after["entities"] - before["entities"],
            "added_relations": after["relations"] - before["relations"]}


def fresh(max_age_s: int = 900) -> None:
    """Sync if the last sync is older than max_age_s (cheap: only new or changed items are read)."""
    last = load()["synced"].get("_at", "")
    try:
        if last and (datetime.now() - datetime.fromisoformat(last)).total_seconds() < max_age_s:
            return
    except ValueError:
        pass
    try:
        sync()
    except Exception:  # a broken source never stops a lookup
        pass


def _mentions(g: dict, text: str, skip: set) -> list[str]:
    """Entities named in a piece of text (whole-word, case-insensitive; names of 3+ characters)."""
    low = " " + re.sub(r"[^\w@.]+", " ", str(text or "").lower()) + " "
    out = []
    for nid, n in g["nodes"].items():
        if nid in skip or n["type"] in ("fact", "event"):
            continue
        for nm in [n["name"], *n.get("aliases", [])]:
            k = norm(nm)
            if len(k) >= 3 and f" {k} " in low:
                out.append(nid)
                break
        if len(out) >= 25:
            break
    return out


def _agent_title(agent: str) -> str:
    try:
        from . import team

        role = team.ROLES.get(agent) or {}
        return role.get("title") or agent
    except Exception:
        return agent


def _recent_reports(limit: int = 300) -> list[dict]:
    try:
        from . import reports

        return [r for _, r in zip(range(limit), reports._iter(status="ok"))]
    except Exception:
        return []


def _browsing(limit: int = 400) -> list[dict]:
    root = Path(skills._cfg()["data_dir"]) / "bip" / "sessions"
    out, seen = [], set()
    if not root.exists():
        return out
    for d in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)[:100]:
        f = d / "events.jsonl"
        if not f.exists():
            continue
        try:
            lines = f.read_text(errors="replace").splitlines()[-500:]
        except OSError:
            continue
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            url = e.get("url_after") or ""
            dom = domain(url) if url.startswith("http") else ""
            if dom and (d.name, dom) not in seen:
                seen.add((d.name, dom))
                out.append({"session": d.name, "domain": dom, "url": url[:300], "agent": e.get("agent", "")})
        if len(out) >= limit:
            break
    return out


def _chats(limit: int = 200) -> list[dict]:
    st = skills.store()
    out = []
    for c in (st.get("conversations", []) or [])[:limit]:
        conv = st.get(f"conv-{c['id']}") or {}
        parts = []
        for m in conv.get("display", []) or conv.get("messages", []) or []:
            if isinstance(m, dict) and m.get("role") == "user":
                t = m.get("text") if isinstance(m.get("text"), str) else m.get("content")
                if isinstance(t, str):
                    parts.append(t)
        if parts:
            out.append({"id": c["id"], "title": c.get("title", ""), "updated": c.get("updated", ""), "text": "\n".join(parts)[:20000]})
    return out


LEARN_PROMPT = """Extract the people, companies, projects, documents, sites, places, events and facts in the text below,
and how they relate. Only what the text states. Reply with JSON only:
{"entities": [{"name": "...", "type": "person|company|project|document|site|place|event|topic", "props": {"role": "...", "email": "...", "website": "..."}}],
 "relations": [{"from": "name", "rel": "works_at|knows|owns|member_of|part_of|about|wrote|attended|located_in|customer_of|competitor_of|interested_in|related_to", "to": "name"}],
 "facts": [{"text": "one short fact", "about": ["name"]}]}
Use "me" for the author ("I", "my"). At most 25 entities.

TEXT:
"""


def learn(text: str, src: dict, model: str | None = None, private: bool = False) -> dict:
    """Have the helper model pull entities, relations and facts out of a text and add them, with provenance."""
    text = str(text or "")[:12000]
    if not text.strip():
        return {"entities": 0, "relations": 0, "facts": 0}
    raw = skills.helper_llm(LEARN_PROMPT + text, model=model, max_tokens=1500, kind="extract", private=private)
    if not raw:
        raise GraphError("no helper model is set up (helper_model in the config, or a main model)")
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    return apply_extraction(data, src)


def apply_extraction(data: dict, src: dict) -> dict:
    counts = {"entities": 0, "relations": 0, "facts": 0}

    def go(g):
        me = _me(g)
        ids: dict[str, str] = {"me": me}
        for e in (data.get("entities") or [])[:25]:
            if not isinstance(e, dict):
                continue
            name = _clean(e.get("name"), 160)
            if not name or name.lower() in ("me", "i"):
                continue
            props = e.get("props") if isinstance(e.get("props"), dict) else {}
            nid = _upsert(g, str(e.get("type") or "topic"), name, props, src)
            if nid:
                ids[name.lower()] = nid
                counts["entities"] += 1

        def ref(x):
            x = str(x or "").strip().lower()
            return ids.get(x) or (me if x in ("me", "i") else resolve(g, x))

        for r in (data.get("relations") or [])[:50]:
            if isinstance(r, dict) and _link(g, ref(r.get("from")), str(r.get("rel") or "related_to"), ref(r.get("to")), src):
                counts["relations"] += 1
        for f in (data.get("facts") or [])[:25]:
            if not isinstance(f, dict) or not _clean(f.get("text")):
                continue
            fid = _upsert(g, "fact", f["text"], {}, src)
            for a in (f.get("about") or [])[:5]:
                _link(g, fid, "about", ref(a), src)
            counts["facts"] += 1
        return counts

    return _update(go)


def learn_from_chats(limit: int = 10) -> dict:
    """Run `learn` over recent chats not learned from yet (your own words only)."""
    done = load()["synced"]
    total = {"entities": 0, "relations": 0, "facts": 0, "chats": 0}
    for c in _chats(limit=100):
        key = f"learned:{c['id']}:{c['updated']}"
        if key in done:
            continue
        r = learn(c["text"], source("chat", f"conv:{c['id']}", c.get("title") or "A chat", c["text"][:300], "owner"),
                  private=True)
        _update(lambda g: g["synced"].__setitem__(key, 1))
        for k in ("entities", "relations", "facts"):
            total[k] += r[k]
        total["chats"] += 1
        if total["chats"] >= limit:
            break
    return total


# --------------------------------------------------------------------------- agent tools

def _who() -> str:
    return skills._cfg().get("team_agent") or "assistant"


def _fmt_node(n: dict, rel_limit: int = 30) -> str:
    props = ", ".join(f"{k}: {v}" for k, v in n.get("props", {}).items() if k != "is_me")
    lines = [f"{n['name']} [{n['type']}, id {n['id']}]" + (f" — {props}" if props else "")
             + (f"  (also: {', '.join(n['aliases'][:5])})" if n.get("aliases") else "")]
    for r in n.get("relations", [])[:rel_limit]:
        arrow = f"{r['rel']} → {r['other_name']}" if r["dir"] == "out" else f"← {r['rel']} — {r['other_name']}"
        src = r["sources"][-1] if r["sources"] else {}
        lines.append(f"  - {arrow} [{r['other_type']}]" + (f" ({r['note']})" if r["note"] else "")
                     + (f"  · from {src.get('kind')}: {src.get('label')}" if src else ""))
    if len(n.get("relations", [])) > rel_limit:
        lines.append(f"  … {len(n['relations']) - rel_limit} more")
    srcs = n.get("sources", [])[-3:]
    if srcs:
        lines.append("  sources: " + "; ".join(f"{s['kind']} ({s.get('label') or s.get('ref')}, {s['at'][:10]})" for s in srcs))
    return "\n".join(lines)


@skill
def graph_search(query: str = "", type: str = "", limit: int = 20) -> str:
    """Search the owner's Personal Intelligence Graph: the people, companies, projects, documents, sites, facts and
    events Argus knows about, and how they connect. Leave query empty to list the most connected.
    type: person, company, project, document, site, topic, fact, event or place (optional)."""
    fresh()
    hits = search(query, type if type in TYPES else "", max(1, min(int(limit or 20), 50)))
    if not hits:
        return f"Nothing in the graph for {query!r}." + ("" if load()["nodes"] else " The graph is empty; it fills as Argus learns.")
    return "\n".join(f"- {h['name']} [{h['type']}, id {h['id']}, {h['links']} links]" for h in hits)


@skill
def graph_about(name: str) -> str:
    """Everything the graph knows about one entity (by name or id): its details, every relation and where each piece
    came from. Use it before writing to or about someone, or to recall context about a company or project."""
    fresh()
    n = about(name)
    return _fmt_node(n) if n else f"No entity called {name!r}. Try graph_search."


@skill
def graph_path(start: str, end: str) -> str:
    """How two entities connect (the shortest chain of relations, up to 4 steps): e.g. how the owner ("me") knows
    someone, or how a company relates to a project."""
    fresh()
    steps = path(start, end)
    if steps is None:
        return "One of those isn't in the graph. Try graph_search."
    if not steps:
        return f"No connection between {start} and {end} within 4 steps."
    return " ; ".join(f"{s['from']} —{s['rel']}→ {s['to']}" if s["forward"] else f"{s['from']} ←{s['rel']}— {s['to']}"
                      for s in steps)


@skill
def graph_remember(name: str, type: str = "topic", relation: str = "", to: str = "", to_type: str = "topic",
                   fact: str = "", details: str = "") -> str:
    """Add to the owner's graph: an entity (name + type), optionally linked to another (relation + to), or a fact
    about it. relation: works_at, knows, owns, member_of, part_of, about, wrote, attended, located_in, customer_of,
    competitor_of, interested_in, related_to. details: optional JSON object of properties, e.g. {"email": "...",
    "role": "CTO", "website": "..."}. Use "me" for the owner. Only record what you actually found, from a real source."""
    try:
        props = json.loads(details) if details else {}
        props = props if isinstance(props, dict) else {}
    except ValueError:
        props = {}
    src = source("agent", f"tool:{_who()}", f"Added by {_agent_title(_who())}", fact or details, _who())
    out = []

    def go(g):
        a = _me(g) if name.strip().lower() in ("me", "i", "owner") else _upsert(g, type, name, props, src)
        if not a:
            return "That entity was deleted by the owner; not re-added."
        out.append(f"{g['nodes'][a]['name']} [{g['nodes'][a]['type']}, id {a}]")
        if to:
            b = _me(g) if to.strip().lower() in ("me", "i", "owner") else (resolve(g, to) or _upsert(g, to_type, to, {}, src))
            if _link(g, a, relation or "related_to", b, src):
                out.append(f"linked: {relation or 'related_to'} → {g['nodes'][b]['name']}")
        if fact:
            fid = _upsert(g, "fact", fact, {}, src)
            _link(g, fid, "about", a, src)
            out.append("fact saved")
        return None

    err = _update(go)
    if fact and not err:  # the evidence engine records it as a claim and says if it contradicts what's known
        try:
            from . import evidence

            for c in evidence.learn(f"{name}: {fact}", src):
                if c["status"] == "conflict":
                    out.append("WARNING: this disagrees with " + ", ".join(
                        f"claim #{r['id']} ({c['attribute']}: {r['value']})" for r in c.get("rivals", []))
                        + "; check the sources (evidence_for) before relying on it")
        except Exception:
            pass
    return err or "Saved to the graph: " + "; ".join(out)


GRAPH_TOOLS = ["graph_search", "graph_about", "graph_path", "graph_remember"]
