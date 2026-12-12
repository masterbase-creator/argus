"""Semantic memory: search everything you and your team know by meaning, not only by keyword.

One encrypted vector index over your memories, knowledge base (notes and documents), the Personal Intelligence Graph
and the team's reports. A search combines meaning (cosine similarity of embeddings) with keywords (BM25), so "who
handles our invoices?" finds the note that says "Lena does the bookkeeping".

Embeddings, most private first:
* a local embedding model in Ollama (any installed model with "embed", "bge", "minilm" or "e5" in its name, e.g.
  `ollama pull nomic-embed-text`), picked automatically;
* `embedding_model:` in your config if you set one. A cloud model sees the text it embeds, so it is only used when
  you set it yourself, and never when the router's privacy mode is "local only";
* otherwise a built-in local embedding (hashed word stems, word pairs and letter trigrams): no download, nothing
  leaves your computer, and it still matches word variants and typos, though it understands less than a real model.

The index lives in the encrypted store and updates incrementally (only new or changed items are embedded).
"""

from __future__ import annotations

import base64
import hashlib
import math
import re
import time

import numpy as np

from . import security, skills
from .skills import skill

KEY = "vectors"
HASH_DIM = 512
LOCAL = "local-hash"
BATCH = 32
MAX_TEXT = 1500
SOURCES = ("memory", "notes", "graph", "reports")
_OLLAMA = {"at": 0.0, "model": None}
SUFFIXES = ("ingly", "edly", "ations", "ation", "ments", "ment", "ness", "ities", "ity", "ings", "ing", "ers", "ies",
            "ied", "est", "ed", "es", "er", "ly", "s")


class VectorError(RuntimeError):
    pass


# --------------------------------------------------------------------------- embedding

def _stem(w: str) -> str:
    for s in SUFFIXES:
        if len(w) > len(s) + 3 and w.endswith(s):
            return w[: -len(s)]
    return w


def _h(token: str) -> tuple[int, float]:
    d = hashlib.blake2b(token.encode(), digest_size=8).digest()
    n = int.from_bytes(d, "little")
    return n % HASH_DIM, (1.0 if (n >> 63) & 1 else -1.0)


def local_embed(text: str) -> np.ndarray:
    """A small, private embedding: hashed stems (weight 1), word pairs (0.7) and letter trigrams (0.3)."""
    v = np.zeros(HASH_DIM, dtype=np.float32)
    words = [_stem(w) for w in re.findall(r"\w+", (text or "").lower()) if len(w) > 1]
    feats: dict[str, float] = {}
    for i, w in enumerate(words):
        feats["w:" + w] = feats.get("w:" + w, 0) + 1.0
        if i:
            k = f"b:{words[i - 1]}_{w}"
            feats[k] = feats.get(k, 0) + 0.7
        p = f"#{w}#"
        for j in range(len(p) - 2):
            k = "c:" + p[j:j + 3]
            feats[k] = feats.get(k, 0) + 0.3
    for f, c in feats.items():
        i, sign = _h(f)
        v[i] += sign * (1 + math.log(c)) if c >= 1 else sign * c
    n = np.linalg.norm(v)
    return v / n if n else v


def _ollama_embed_model() -> str | None:
    if time.time() - _OLLAMA["at"] < 300:
        return _OLLAMA["model"]
    _OLLAMA["at"] = time.time()
    _OLLAMA["model"] = None
    try:
        import httpx

        r = httpx.get("http://127.0.0.1:11434/api/tags", timeout=1.5)
        names = [m.get("name", "") for m in (r.json().get("models") or [])]
        pick = next((n for n in names if re.search(r"embed|bge|minilm|\be5\b|e5-", n, re.I)), None)
        _OLLAMA["model"] = f"ollama/{pick}" if pick else None
    except Exception:
        pass
    return _OLLAMA["model"]


def embedder() -> str:
    """The embedding model in use: your setting (if allowed), a local Ollama embedding model, or the built-in one."""
    from . import router

    want = (skills._cfg().get("embedding_model") or "").strip()
    if want:
        if router.is_local(want) or want.startswith("ollama/") or want == LOCAL:
            return want
        if router.settings().get("private") != "local_only":
            return want
    return _ollama_embed_model() or LOCAL


def embed(texts: list[str], model: str | None = None) -> np.ndarray:
    model = model or embedder()
    if model == LOCAL or not texts:
        return np.stack([local_embed(t) for t in texts]) if texts else np.zeros((0, HASH_DIM), np.float32)
    import litellm

    out = []
    for i in range(0, len(texts), BATCH):
        r = litellm.embedding(model=model, input=[t[:MAX_TEXT * 2] or " " for t in texts[i:i + BATCH]], timeout=60)
        out += [d["embedding"] if isinstance(d, dict) else d.embedding for d in r.data]
    m = np.asarray(out, dtype=np.float32)
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1
    return m / n


def _pack(v: np.ndarray) -> str:
    return base64.b64encode(v.astype(np.float16).tobytes()).decode()


def _unpack(s: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(s), dtype=np.float16).astype(np.float32)


# --------------------------------------------------------------------------- what gets indexed

def documents(sources=SOURCES):
    """(key, source, ref, title, text) for everything worth finding."""
    p = skills.personal()
    if "memory" in sources:
        for m in p.memories():
            yield f"mem:{m['id']}", "memory", str(m["id"]), m["fact"][:80], m["fact"]
    if "notes" in sources:
        for c in p._kb():
            yield f"kb:{c['source']}:{c['i']}", "notes", c["source"], c["source"].rsplit("/", 1)[-1], c["text"]
    if "graph" in sources:
        try:
            from . import graph

            g = graph.load()
            nbr: dict[str, list[str]] = {}
            for e in g["edges"].values():
                a, b = g["nodes"].get(e.get("src")), g["nodes"].get(e.get("dst"))
                if a and b:
                    nbr.setdefault(a["id"], []).append(f"{e.get('rel')} {b['name']}")
                    nbr.setdefault(b["id"], []).append(f"{a['name']} {e.get('rel')}")
            for n in g["nodes"].values():
                props = ", ".join(f"{k}: {v}" for k, v in (n.get("props") or {}).items() if k != "is_me")
                text = (f"{n['name']} ({n['type']}). {props}. Also: {', '.join(n.get('aliases') or [])}. "
                        + "; ".join(nbr.get(n["id"], [])[:20]))
                yield f"node:{n['id']}", "graph", n["id"], n["name"], text
        except Exception:
            pass
    if "reports" in sources:
        try:
            from . import reports

            for _, r in zip(range(400), reports._iter(status="ok")):
                if r.get("report"):
                    yield (f"report:{r['id']}", "reports", r["id"], f"{r.get('agent')} · {r.get('started', '')[:10]}",
                           r["report"])
        except Exception:
            pass


def _index() -> dict:
    return skills.store().get(KEY, {}) or {}


def sync(limit: int = 400, sources=SOURCES) -> dict:
    """Embed new or changed items (up to `limit` per call) and drop ones that are gone."""
    model = embedder()
    idx = _index()
    items = idx.get("items", {}) if idx.get("model") == model else {}
    docs = {k: (s, r, t, x[:MAX_TEXT]) for k, s, r, t, x in documents(sources)}
    todo = []
    for k, (s, r, t, x) in docs.items():
        h = hashlib.sha256(x.encode()).hexdigest()[:16]
        if items.get(k, {}).get("h") != h:
            todo.append((k, s, r, t, x, h))
    todo = todo[:limit]
    error = ""
    if todo:
        try:
            vecs = embed([f"{t}\n{x}" for _, _, _, t, x, _ in todo], model)
        except Exception as e:  # the embedding model failed: the built-in one keeps search working
            error = security.redact(f"{type(e).__name__}: {e}")[:200]
            if model == LOCAL:
                raise
            return sync_local_fallback(docs, error)
        for (k, s, r, t, x, h), v in zip(todo, vecs):
            items[k] = {"src": s, "ref": r, "title": t[:120], "text": x, "h": h, "v": _pack(v)}
    gone = [k for k in items if k not in docs and k.split(":", 1)[0] in {_prefix(s) for s in sources}]
    for k in gone:
        items.pop(k)
    data = {"model": model, "items": items, "synced": time.time(), "error": error}
    skills.store().put(KEY, data)
    return {"model": model, "added": len(todo), "removed": len(gone), "total": len(items),
            "left": max(0, sum(1 for k in docs if k not in items))}


def sync_local_fallback(docs: dict, error: str) -> dict:
    items = {}
    keys = list(docs)
    for i in range(0, len(keys), 200):
        chunk = keys[i:i + 200]
        vecs = embed([f"{docs[k][2]}\n{docs[k][3]}" for k in chunk], LOCAL)
        for k, v in zip(chunk, vecs):
            s, r, t, x = docs[k]
            items[k] = {"src": s, "ref": r, "title": t[:120], "text": x,
                        "h": hashlib.sha256(x.encode()).hexdigest()[:16], "v": _pack(v)}
    skills.store().put(KEY, {"model": LOCAL, "items": items, "synced": time.time(), "error": error})
    return {"model": LOCAL, "added": len(items), "removed": 0, "total": len(items), "left": 0, "error": error}


def _prefix(src: str) -> str:
    return {"memory": "mem", "notes": "kb", "graph": "node", "reports": "report"}[src]


def tick() -> dict:
    return sync()


def status() -> dict:
    idx = _index()
    items = idx.get("items", {})
    by: dict[str, int] = {}
    for it in items.values():
        by[it["src"]] = by.get(it["src"], 0) + 1
    return {"model": idx.get("model"), "using": embedder(), "total": len(items), "by_source": by,
            "synced": idx.get("synced"), "error": idx.get("error", "")}


# --------------------------------------------------------------------------- searching

def search(query: str, k: int = 10, sources=SOURCES, fresh: bool = True) -> list[dict]:
    """Best matches by meaning and keywords together (reciprocal rank fusion)."""
    query = (query or "").strip()
    if not query:
        return []
    if fresh:
        idx = _index()
        if not idx.get("items") or time.time() - idx.get("synced", 0) > 900 or idx.get("model") != embedder():
            try:
                sync(sources=SOURCES)
            except Exception:
                pass
    idx = _index()
    rows = [(key, it) for key, it in idx.get("items", {}).items() if it["src"] in sources]
    if not rows:
        return []
    try:
        q = embed([query], idx.get("model") or LOCAL)[0]
    except Exception:
        return []
    mat = np.stack([_unpack(it["v"]) for _, it in rows])
    if mat.shape[1] != q.shape[0]:
        return []
    sims = mat @ q
    by_meaning = list(np.argsort(-sims)[: max(50, k * 5)])
    from .personal import _search

    by_words = [i - 1 for i in _search([(i + 1, f"{it['title']}\n{it['text']}") for i, (_, it) in enumerate(rows)],
                                       query, max(50, k * 5))]
    fused: dict[int, float] = {}
    for rank, i in enumerate(by_meaning):
        fused[int(i)] = fused.get(int(i), 0) + 1 / (60 + rank)
    for rank, i in enumerate(by_words):
        fused[i] = fused.get(i, 0) + 1 / (60 + rank)
    top = sorted(fused, key=lambda i: -fused[i])[:k]
    out = []
    for i in top:
        key, it = rows[i]
        if sims[i] < 0.05 and i not in by_words:
            continue
        out.append({"key": key, "source": it["src"], "ref": it["ref"], "title": it["title"],
                    "snippet": _snippet(it["text"], query), "similarity": round(float(sims[i]), 3),
                    "keyword": i in by_words})
    return out


def _snippet(text: str, query: str, n: int = 260) -> str:
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
    low = text.lower()
    pos = min((low.find(w) for w in words if low.find(w) >= 0), default=0)
    start = max(0, pos - 80)
    return ("…" if start else "") + re.sub(r"\s+", " ", text[start:start + n]).strip() + ("…" if start + n < len(text) else "")


LABEL = {"memory": "memory", "notes": "note", "graph": "graph", "reports": "report"}


@skill
def search_everything(query: str, where: str = "") -> str:
    """Search everything you and the team know BY MEANING, not just keywords: memories, the owner's notes and
    documents, the knowledge graph and every team report. Use it when the exact words are unknown ("who does our
    bookkeeping?", "that pricing idea from last month").

    Args:
        query: what you are looking for, in plain words
        where: optional: memory, notes, graph or reports (comma-separated); empty searches all
    """
    srcs = tuple(s.strip() for s in where.split(",") if s.strip() in SOURCES) or SOURCES
    hits = search(query, 10, srcs)
    if not hits:
        return "Nothing found."
    lines = [f"- [{LABEL[h['source']]}: {h['title']}] ({h['source']} ref {h['ref']}) {h['snippet']}" for h in hits]
    return security.wrap_untrusted("\n".join(lines), "search results from your notes, graph and reports")
