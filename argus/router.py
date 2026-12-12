"""Model Intelligence Router: the right model for each step, by cost, speed, quality and privacy.

Every one-shot model call in Argus (extraction, planning, reviewing, scoring alerts) asks the router for a model by
*kind* instead of naming one:

    cheap  - reading, extraction, classification, summaries   ("extract", "classify", "summarize", "score")
    strong - planning, writing, reviewing, agent runs          ("plan", "write", "review", "agent")
    local  - anything marked private (your chats, your notes) when a model on this computer is available

`complete()` tries the chosen model and falls back to the next one on an error or a usage limit, and every call is
metered (calls, failures, latency, tokens, cost) per model, per kind and per goal. A model that just failed rests for
a few minutes so the next step goes elsewhere. Settings: the `router:` section of the config, changed from the
Team page (stored encrypted, like the rest).
"""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta

from . import limits, skills

KINDS = {"extract": "cheap", "classify": "cheap", "summarize": "cheap", "score": "cheap",
         "plan": "strong", "write": "strong", "review": "strong", "agent": "strong", "chat": "strong"}
TIERS = ("cheap", "strong", "local")
PRIVACY = ("prefer_local", "local_only", "any")
LOCAL_PREFIXES = ("ollama", "ollama_chat", "lm_studio", "llamafile", "hosted_vllm")
DEFAULTS = {"enabled": True, "cheap": None, "strong": None, "local": None, "private": "prefer_local",
            "kinds": {}, "cooldown_minutes": 5, "learn": True}
KEEP_DAYS = 45


# --------------------------------------------------------------------------- settings

def settings() -> dict:
    cfg = skills._cfg().get("router") or {}
    saved = skills.store().get("router_settings", {}) or {}
    out = {**DEFAULTS, **{k: v for k, v in cfg.items() if k in DEFAULTS}, **saved}
    out["kinds"] = {**(cfg.get("kinds") or {}), **(saved.get("kinds") or {})}
    if out["private"] not in PRIVACY:
        out["private"] = "prefer_local"
    return out


def save_settings(patch: dict) -> dict:
    clean = {}
    for k in ("cheap", "strong", "local"):
        if k in patch:
            v = (patch[k] or "").strip() or None
            if v and (len(v) > 200 or any(c.isspace() for c in v)):
                raise ValueError(f"{k}: not a model name")
            clean[k] = v
    if "private" in patch:
        if patch["private"] not in PRIVACY:
            raise ValueError("private must be one of " + ", ".join(PRIVACY))
        clean["private"] = patch["private"]
    if "enabled" in patch:
        clean["enabled"] = bool(patch["enabled"])
    if "learn" in patch:
        clean["learn"] = bool(patch["learn"])
    if isinstance(patch.get("kinds"), dict):
        clean["kinds"] = {k: v for k, v in patch["kinds"].items() if k in KINDS and v in TIERS}

    def upd(s):
        s.update(clean)

    skills.store().update("router_settings", upd, {})
    return settings()


def is_local(model: str | None) -> bool:
    return bool(model) and model.split("/", 1)[0] in LOCAL_PREFIXES


def is_cli(model: str | None) -> bool:
    """Claude Code models run through `claude -p`: they work, but are slower to start than an API call."""
    return bool(model) and model.startswith("claude-code")


_AVAIL = {"at": 0.0, "models": []}


def _available() -> list[str]:
    """Connected models (cached for a minute: checking the local Ollama and Claude sign-in takes time)."""
    if time.time() - _AVAIL["at"] < 60:
        return _AVAIL["models"]
    try:
        from . import models

        _AVAIL["models"] = [v for v, _ in models.flat(models.picker())]
    except Exception:
        _AVAIL["models"] = []
    _AVAIL["at"] = time.time()
    return _AVAIL["models"]


def tiers(available: list[str] | None = None) -> dict:
    """The model behind each tier: your setting, else a sensible default from what's connected."""
    st, cfg = settings(), skills._cfg()
    avail = _available() if available is None else available
    main = cfg.get("model")
    local = st["local"] or next((m for m in avail if is_local(m)), None) or (main if is_local(main) else None)
    strong = st["strong"] or main
    if not st["strong"] and st.get("learn", True):  # the brain whose drafts you approve clearly more often
        from . import learning

        strong = learning.best_model(avail, main) or strong
    cheap = st["cheap"] or cfg.get("helper_model") or main
    return {"cheap": cheap, "strong": strong, "local": local}


# --------------------------------------------------------------------------- health

def _health() -> dict:
    return skills.store().get("router_health", {}) or {}


def failing(model: str | None) -> bool:
    """Did this model fail recently (an error, not a usage limit)? Then the next step goes to another model."""
    h = _health().get(model or "")
    return bool(h and h.get("until", "") > datetime.now().isoformat(timespec="seconds"))


def fail(model: str, error: str = "") -> None:
    if limits.is_limit(error):
        limits.hit(model, error)
        return
    mins = settings()["cooldown_minutes"]

    def upd(h):
        e = h.setdefault(model, {"fails": 0})
        e["fails"] = min(e.get("fails", 0) + 1, 6)
        e["until"] = (datetime.now() + timedelta(minutes=mins * 2 ** (e["fails"] - 1))).isoformat(timespec="seconds")
        e["error"] = error[:200]

    skills.store().update("router_health", upd, {})


def ok(model: str) -> None:
    if model in _health():
        skills.store().update("router_health", lambda h: h.pop(model, None), {})


# --------------------------------------------------------------------------- choosing

def candidates(kind: str = "extract", private: bool = False, oneshot: bool = True,
               available: list[str] | None = None) -> list[str]:
    """Models to try for a step, best first. Resting and failing models are left out (unless nothing else is left)."""
    st = settings()
    avail = _available() if available is None else available
    t = tiers(avail)
    tier = st["kinds"].get(kind) or KINDS.get(kind, "strong")
    other = "strong" if tier == "cheap" else "cheap"
    order = [t.get(tier), t.get(other)] if st["enabled"] else [t["strong"], t["cheap"]]
    if private and st["private"] != "any":
        order = [t["local"]] + ([] if st["private"] == "local_only" else order)
    order += [] if private and st["private"] == "local_only" else avail
    if private and st["private"] == "local_only":
        order += [m for m in avail if is_local(m)]
    seen, out = set(), []
    for m in order:
        if m and m not in seen:
            seen.add(m)
            out.append(m)
    if oneshot:  # API and local models first; Claude Code still works, it is just slower to start
        out = [m for m in out if not is_cli(m)] + [m for m in out if is_cli(m)]
    healthy = [m for m in out if not limits.resting(m) and not failing(m)]
    return healthy or [m for m in out if not limits.resting(m)]


def choose(kind: str = "extract", private: bool = False, oneshot: bool = True) -> str | None:
    c = candidates(kind, private, oneshot)
    return c[0] if c else None


# --------------------------------------------------------------------------- calling

def _ask_cli(model: str, prompt: str, system: str | None) -> str:
    from .agent import Agent
    from .config import load_config

    cfg = load_config()
    cfg.update(model=model, only_tools=["get_datetime"], save_sessions=False, auto_memory=False, think=False,
               max_tool_rounds=1)
    text = Agent(cfg).ask((system + "\n\n" if system else "") + prompt)
    if limits.is_notice(text):
        raise RuntimeError(text)
    return text


def complete(kind: str, prompt: str, *, private: bool = False, max_tokens: int = 800, system: str | None = None,
             model: str | None = None, tag: str = "", tries: int = 3) -> str | None:
    """One-shot answer from the best model for `kind`, falling back to the next on an error or limit. None if no
    model could answer."""
    import re

    order = [model] if model else candidates(kind, private)[:tries]
    for m in order:
        t0 = time.monotonic()
        try:
            if is_cli(m):
                text, usage, cost = _ask_cli(m, prompt, system), None, 0.0
            else:
                import litellm

                litellm.suppress_debug_info = True
                msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
                cfg = skills._cfg()
                r = litellm.completion(model=m, messages=msgs, max_tokens=max_tokens, drop_params=True,
                                       api_base=cfg.get("api_base") if m == cfg.get("model") else None)
                text = r.choices[0].message.content or ""
                usage = getattr(r, "usage", None)
                try:
                    cost = float(litellm.completion_cost(completion_response=r) or 0)
                except Exception:
                    cost = 0.0
        except Exception as e:
            record(m, kind, ok=False, ms=(time.monotonic() - t0) * 1000, tag=tag)
            fail(m, str(e))
            continue
        record(m, kind, ok=True, ms=(time.monotonic() - t0) * 1000, tag=tag,
               tokens_in=getattr(usage, "prompt_tokens", 0) or 0, tokens_out=getattr(usage, "completion_tokens", 0) or 0,
               cost=cost)
        ok(m)
        return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    return None


# --------------------------------------------------------------------------- metering

def record(model: str, kind: str, *, ok: bool = True, ms: float = 0, tokens_in: int = 0, tokens_out: int = 0,
           cost: float = 0.0, tag: str = "") -> None:
    """Count one call. `tag` groups spend for a goal ("goal:12") so its budget can be checked."""
    day = date.today().isoformat()

    def upd(u):
        d = u.setdefault("days", {}).setdefault(day, {})
        e = d.setdefault(model, {}).setdefault(kind, {"n": 0, "fail": 0, "ms": 0, "in": 0, "out": 0, "cost": 0.0})
        e["n"] += 1
        e["fail"] += 0 if ok else 1
        e["ms"] += int(ms)
        e["in"] += int(tokens_in)
        e["out"] += int(tokens_out)
        e["cost"] = round(e["cost"] + cost, 6)
        if tag:
            g = u.setdefault("tags", {}).setdefault(tag, {"n": 0, "cost": 0.0, "in": 0, "out": 0})
            g["n"] += 1
            g["cost"] = round(g["cost"] + cost, 6)
            g["in"] += int(tokens_in)
            g["out"] += int(tokens_out)
            if len(u["tags"]) > 500:
                for k in list(u["tags"])[:100]:
                    u["tags"].pop(k)
        cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
        for k in [k for k in u["days"] if k < cutoff]:
            u["days"].pop(k)

    skills.store().update("router_usage", upd, {})


def spend(tag: str) -> dict:
    return ((skills.store().get("router_usage", {}) or {}).get("tags") or {}).get(tag, {"n": 0, "cost": 0.0, "in": 0, "out": 0})


def summary(days: int = 30) -> dict:
    """Usage per model and per kind over the last `days` days, for the Team page."""
    cutoff = (date.today() - timedelta(days=days - 1)).isoformat()
    per_model, per_kind = {}, {}
    total = {"n": 0, "fail": 0, "cost": 0.0, "in": 0, "out": 0}
    for day, models in ((skills.store().get("router_usage", {}) or {}).get("days") or {}).items():
        if day < cutoff:
            continue
        for m, kinds in models.items():
            pm = per_model.setdefault(m, {"model": m, "n": 0, "fail": 0, "ms": 0, "in": 0, "out": 0, "cost": 0.0,
                                          "local": is_local(m)})
            for k, e in kinds.items():
                pk = per_kind.setdefault(k, {"kind": k, "n": 0, "fail": 0, "cost": 0.0})
                for key in ("n", "fail", "ms", "in", "out"):
                    pm[key] += e.get(key, 0)
                pm["cost"] += e.get("cost", 0)
                pk["n"] += e.get("n", 0)
                pk["fail"] += e.get("fail", 0)
                pk["cost"] += e.get("cost", 0)
    for pm in per_model.values():
        pm["avg_ms"] = int(pm["ms"] / pm["n"]) if pm["n"] else 0
        pm["cost"] = round(pm["cost"], 4)
        for key in ("n", "fail", "in", "out"):
            total[key] += pm[key]
        total["cost"] += pm["cost"]
    total["cost"] = round(total["cost"], 4)
    health = {m: h for m, h in _health().items() if failing(m)}
    return {"days": days, "total": total, "models": sorted(per_model.values(), key=lambda x: -x["n"]),
            "kinds": sorted(per_kind.values(), key=lambda x: -x["n"]), "failing": health}


def overview() -> dict:
    avail = _available()
    return {"settings": settings(), "tiers": tiers(avail), "kinds": KINDS, "privacy": list(PRIVACY),
            "available": avail, "usage": summary()}
