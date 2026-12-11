"""The personal layer: profile, memories, learned preferences and your own knowledge base.

All of it is stored encrypted (see store.py) and searched with SQLite FTS5 (BM25 ranking) in memory, so
nothing is ever written to disk in plaintext and no embedding service sees your data.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from .store import Store

PROFILE_FIELDS = ["name", "pronouns", "location", "timezone", "language", "occupation", "interests",
                  "goals", "projects", "writing_style", "answer_style", "dietary", "family", "notes"]

DOC_EXTS = {".md", ".txt", ".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".csv", ".html", ".htm", ".json", ".epub",
            ".rtf", ".org", ".rst", ".py", ".js", ".ts", ".go", ".rs", ".java", ".ipynb", ".yaml", ".yml", ".tex"}


def _fts_query(q: str) -> str:
    words = [w for w in re.findall(r"\w+", q.lower()) if len(w) > 1]
    return " OR ".join(f'"{w}"' for w in words[:30])


def _search(rows: list[tuple[int, str]], query: str, k: int) -> list[int]:
    """BM25 search over (id, text) rows. Returns ids, best first."""
    fq = _fts_query(query)
    if not fq or not rows:
        return []
    db = sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE t USING fts5(body, tokenize='porter unicode61')")
    db.executemany("INSERT INTO t(rowid, body) VALUES (?, ?)", rows)
    try:
        return [r[0] for r in db.execute("SELECT rowid FROM t WHERE t MATCH ? ORDER BY bm25(t) LIMIT ?", (fq, k))]
    finally:
        db.close()


class Personal:
    def __init__(self, store: Store):
        self.store = store
        self._kb_cache: tuple[int, list[dict]] | None = None

    # ------------------------------------------------------------------ profile
    def profile(self) -> dict:
        return self.store.get("profile", {})

    def set_profile(self, field: str, value: str) -> None:
        p = self.profile()
        if value.strip():
            p[field.strip().lower()] = value.strip()
        else:
            p.pop(field.strip().lower(), None)
        self.store.put("profile", p)

    # ------------------------------------------------------------------ memories
    def memories(self) -> list[dict]:
        return self.store.get("memory", [])

    def add_memory(self, fact: str, source: str = "assistant") -> int:
        items = self.memories()
        fact = fact.strip()
        if any(m["fact"].lower() == fact.lower() for m in items):
            return next(m["id"] for m in items if m["fact"].lower() == fact.lower())
        new_id = max((m["id"] for m in items), default=0) + 1
        items.append({"id": new_id, "fact": fact, "source": source, "ts": datetime.now().isoformat(timespec="seconds")})
        self.store.put("memory", items)
        return new_id

    def delete_memory(self, mem_id: int) -> bool:
        items = self.memories()
        kept = [m for m in items if m["id"] != mem_id]
        self.store.put("memory", kept)
        return len(kept) < len(items)

    def search_memories(self, query: str, k: int = 10) -> list[dict]:
        items = self.memories()
        if not query.strip():
            return items[-k:]
        by_id = {m["id"]: m for m in items}
        return [by_id[i] for i in _search([(m["id"], m["fact"]) for m in items], query, k)]

    # ------------------------------------------------------------------ preferences (feedback)
    def preferences(self) -> list[dict]:
        return self.store.get("preferences", [])

    def add_feedback(self, good: bool, answer: str, note: str = "") -> None:
        prefs = self.preferences()
        prefs.append({"good": good, "note": note.strip(), "excerpt": answer.strip()[:300],
                      "ts": datetime.now().isoformat(timespec="seconds")})
        self.store.put("preferences", prefs[-200:])

    # ------------------------------------------------------------------ knowledge base
    def _kb(self) -> list[dict]:
        return self.store.get("kb", [])

    def kb_sources(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for c in self._kb():
            out[c["source"]] = out.get(c["source"], 0) + 1
        return out

    def kb_add(self, source: str, text: str, chunk: int = 1200, overlap: int = 200) -> int:
        kb = [c for c in self._kb() if c["source"] != source]
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        n, i = 0, 0
        while i < len(text):
            piece = text[i:i + chunk]
            if piece.strip():
                kb.append({"source": source, "i": n, "text": piece,
                           "h": hashlib.sha256(piece.encode()).hexdigest()[:12]})
                n += 1
            i += chunk - overlap
        self.store.put("kb", kb)
        self._kb_cache = None
        return n

    def kb_remove(self, source: str) -> int:
        kb = self._kb()
        kept = [c for c in kb if c["source"] != source and not c["source"].startswith(source.rstrip("/") + "/")]
        self.store.put("kb", kept)
        self._kb_cache = None
        return len(kb) - len(kept)

    def kb_search(self, query: str, k: int = 6) -> list[dict]:
        kb = self._kb()
        ids = _search([(i + 1, f"{c['source']}\n{c['text']}") for i, c in enumerate(kb)], query, k)
        return [kb[i - 1] for i in ids]

    # ------------------------------------------------------------------ prompt context
    def context_block(self, max_memories: int = 40) -> str:
        parts = []
        prof = self.profile()
        if prof:
            parts.append("About the user (their own profile):\n" + "\n".join(f"- {k}: {v}" for k, v in prof.items()))
        mems = self.memories()[-max_memories:]
        if mems:
            parts.append("Things you remember about the user:\n" + "\n".join(f"- {m['fact']}" for m in mems))
        prefs = self.preferences()[-15:]
        if prefs:
            lines = [f"- {'Liked' if p['good'] else 'Disliked'}: {p['note'] or p['excerpt'][:120]}" for p in prefs]
            parts.append("How the user wants answers (from their feedback):\n" + "\n".join(lines))
        if self._kb():
            parts.append(f"The user has a personal knowledge base ({len(self.kb_sources())} documents). "
                         "Use search_my_notes when their own notes/files could help.")
        return "\n\n".join(parts)


def iter_documents(root: Path, max_bytes: int = 20_000_000):
    """Yield learnable files under root (skips hidden dirs, venvs, node_modules, huge files)."""
    if root.is_file():
        yield root
        return
    skip = {"node_modules", ".git", ".venv", "venv", "__pycache__", "dist", "build", ".cache"}
    for p in sorted(root.rglob("*")):
        if any(part.startswith(".") or part in skip for part in p.relative_to(root).parts[:-1]):
            continue
        if p.is_file() and p.suffix.lower() in DOC_EXTS and not p.name.startswith(".") and p.stat().st_size <= max_bytes:
            yield p
