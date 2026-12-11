"""The model picker: which providers you can use, and which of their models to show.

Argus doesn't hard-code a list of model names that would go stale. Names and versions come from the model list that
ships with LiteLLM (`litellm.model_cost`), so updating LiteLLM brings new models. For each provider the picker shows
a few *featured* models (the newest general-purpose ones) and keeps the full list behind "More models".

Three kinds of providers:

* ``subscription``: Claude (through the Claude Code CLI) and ChatGPT (through LiteLLM's device sign-in). No API key.
* ``api``: a provider you've added an API key for (Anthropic, OpenAI, Gemini, xAI, DeepSeek, Qwen, Kimi, GLM, ...).
* ``local``: models running in Ollama on this computer.

The web app calls :func:`picker` for the menu and :func:`is_allowed` before every chat, so a chat can only use a
model of a provider that is actually connected.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache

# Claude Code resolves these aliases to the newest model of each family (`claude --model opus`).
# Order and notes follow Claude's own model picker.
CLAUDE_FAMILIES = (("opus", "Default"), ("sonnet", ""), ("fable", "Requires usage credits"), ("haiku", ""))

# API providers: id -> (display name, API key variable, catalog provider, model-string prefix, region tag).
# The catalog provider is LiteLLM's `litellm_provider`; some catalogs store names without the prefix.
API_PROVIDERS: dict[str, tuple[str, str, str, str, str]] = {
    "anthropic": ("Claude API", "ANTHROPIC_API_KEY", "anthropic", "anthropic/", ""),
    "openai": ("OpenAI", "OPENAI_API_KEY", "openai", "openai/", ""),
    "gemini": ("Google Gemini", "GEMINI_API_KEY", "gemini", "gemini/", ""),
    "xai": ("xAI Grok", "XAI_API_KEY", "xai", "xai/", ""),
    "mistral": ("Mistral", "MISTRAL_API_KEY", "mistral", "mistral/", ""),
    "deepseek": ("DeepSeek", "DEEPSEEK_API_KEY", "deepseek", "deepseek/", "China"),
    "dashscope": ("Qwen (Alibaba Cloud)", "DASHSCOPE_API_KEY", "dashscope", "dashscope/", "China"),
    "moonshot": ("Kimi (Moonshot AI)", "MOONSHOT_API_KEY", "moonshot", "moonshot/", "China"),
    "zai": ("GLM (Z.ai / Zhipu)", "ZAI_API_KEY", "zai", "zai/", "China"),
    "minimax": ("MiniMax", "MINIMAX_API_KEY", "minimax", "minimax/", "China"),
    "volcengine": ("Doubao (Volcano Engine)", "VOLCENGINE_API_KEY", "volcengine", "volcengine/", "China"),
    "tencent": ("Tencent Cloud", "TENCENT_API_KEY", "tencent", "tencent/", "China"),
    "groq": ("Groq", "GROQ_API_KEY", "groq", "groq/", ""),
    "openrouter": ("OpenRouter", "OPENROUTER_API_KEY", "openrouter", "openrouter/", ""),
}

FEATURED = 4  # models shown per provider before "More models"

# Names that are snapshots, previews or special-purpose models: kept under "More models", never featured.
_NOT_FEATURED = re.compile(
    r"\d{4}-\d{2}-\d{2}|-\d{6,}|-\d{4}$|preview|exp|beta|latest|embed|tts|vision|image|search|audio|realtime|"
    r"transcrib|moderation|robotics|computer-use|deep-research|customtools|learnlm|gemma|cyber|law|rosalind|"
    r"discovery|instant|highspeed|lightning|-v1-|mythos|-code\b|coder|codex|healthcare|guard|genie|-gv\d|-\d{4}-|"
    r"non-reasoning|thinking|flashx|-vl-|-vl$", re.I)

# Featured models come from the provider's own family (Alibaba Cloud also hosts GLM and DeepSeek, for example).
OWN_FAMILY = {"openai": r"gpt-|o\d", "gemini": r"gemini-", "xai": r"grok-", "dashscope": r"qwen", "moonshot": r"kimi-",
              "zai": r"glm-", "minimax": r"minimax-", "deepseek": r"deepseek-", "volcengine": r"doubao-",
              "mistral": r"(mistral|magistral|devstral|ministral|codestral|pixtral)-", "tencent": r"(hunyuan|hy)-"}

_WORDS = {"gpt": "GPT", "glm": "GLM", "deepseek": "DeepSeek", "minimax": "MiniMax", "qwen": "Qwen", "kimi": "Kimi",
          "grok": "Grok", "gemini": "Gemini", "doubao": "Doubao", "mistral": "Mistral", "llama": "Llama"}


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """LiteLLM's bundled model list (Argus sets LITELLM_LOCAL_MODEL_COST_MAP, so this never goes online)."""
    try:
        import litellm

        return dict(litellm.model_cost)
    except Exception:
        return {}


def pretty(name: str) -> str:
    """'claude-opus-5-5' -> 'Opus 5.5', 'gpt-6.2-sol' -> 'GPT-6.2 Sol', 'kimi-k3.1-pro' -> 'Kimi K3.1 Pro'."""
    name = name.rsplit("/", 1)[-1]
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?", name)
    if m:
        return f"{m[1].title()} {m[2]}" + (f".{m[3]}" if m[3] else "")
    out = []
    for tok in name.replace("_", "-").split("-"):
        low = tok.lower()
        if low in _WORDS:
            out.append(_WORDS[low])
        elif re.fullmatch(r"[a-z]\d[\d.]*", low):  # v4, k3.1, m3
            out.append(tok.upper())
        elif re.fullmatch(r"[\d.]+[a-z]?", low):
            out.append(tok)
        else:
            out.append(tok[:1].upper() + tok[1:])
    text = " ".join(out)
    return re.sub(r"^(GPT|GLM) (\d)", r"\1-\2", text).replace("Oss", "OSS")  # GPT-6.2, GLM-5.3 are written with a hyphen


def _version(name: str) -> tuple:
    """Numbers in a model name, for 'newest first' sorting: 'gpt-6.2-sol' -> (6, 2)."""
    return tuple(int(n) for n in re.findall(r"\d+", name.rsplit("/", 1)[-1].split("-20")[0])[:3]) or (0,)


def _catalog_models(provider: str, prefix: str) -> list[str]:
    """Full model strings (with the prefix LiteLLM expects) for one catalog provider, chat models only."""
    out = []
    for key, info in _catalog().items():
        if info.get("litellm_provider") != provider or info.get("mode") not in ("chat", "responses"):
            continue
        out.append(key if key.startswith(prefix) else prefix + key)
    return sorted(set(out), key=lambda m: (_version(m), m), reverse=True)


def _featured(models: list[str], n: int = FEATURED, family: str | None = None) -> list[str]:
    """The newest general-purpose models: no snapshots or previews, the provider's own family first."""
    picks = [m for m in models if not _NOT_FEATURED.search(m.split("/", 1)[-1])]
    if family:
        own = [m for m in picks if re.match(family, m.rsplit("/", 1)[-1], re.I)]
        picks = own or picks
    return (picks or models)[:n]


def _claude_api_featured(models: list[str]) -> list[str]:
    """Claude API: the newest model of each family, in Claude's own order (Opus, Sonnet, Fable, Haiku)."""
    out = []
    for fam, _ in CLAUDE_FAMILIES:
        fam_models = [m for m in models if re.fullmatch(rf"anthropic/claude-{fam}-\d+(-\d{{1,2}})?", m)]
        if fam_models:
            out.append(fam_models[0])
    return out or _featured(models)


def _claude_versions() -> dict[str, str]:
    """Newest catalogued version per Claude family, e.g. {'opus': 'Opus 5.5'}."""
    best: dict[str, str] = {}
    for key, info in _catalog().items():
        m = re.fullmatch(r"(?:anthropic/)?claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?", key)
        if m and info.get("litellm_provider") == "anthropic":
            fam = m[1]
            if fam not in best or _version(key) > _version(best[fam]):
                best[fam] = key
    return {fam: pretty(k) for fam, k in best.items()}


def _row(value: str, label: str, note: str = "") -> dict:
    return {"value": value, "label": label, "note": note}


def picker(claude: dict | None = None, chatgpt: bool | None = None, local: list[str] | None = None) -> list[dict]:
    """Connected providers with their featured models, best first. Each: {id, name, kind, region, models, more}.

    `claude`, `chatgpt` and `local` can be passed in when the caller already knows them (saves slow checks).
    """
    from . import auth

    claude = auth.claude_status() if claude is None else claude
    chatgpt = auth.chatgpt_status() if chatgpt is None else chatgpt
    local = auth.ollama_models() if local is None else local
    groups = []
    if claude.get("loggedIn") or claude.get("unknown"):
        names = _claude_versions()
        rows = [_row(f"claude-code/{fam}", names.get(fam, fam.title()), note) for fam, note in CLAUDE_FAMILIES]
        who = claude.get("email") or claude.get("emailAddress") or ""
        groups.append({"id": "claude", "name": "Claude", "kind": "subscription", "region": "",
                       "detail": ("signed in as " + who) if who else ("checking sign-in" if claude.get("unknown") else "subscription"),
                       "models": rows, "more": 0})
    if chatgpt:
        all_ = _catalog_models("chatgpt", "chatgpt/") or [m for m in _catalog() if m.startswith("chatgpt/gpt")]
        feat = _featured(all_)
        groups.append({"id": "chatgpt", "name": "ChatGPT", "kind": "subscription", "region": "", "detail": "subscription",
                       "models": [_row(m, pretty(m), "Default" if i == 0 else "") for i, m in enumerate(feat)],
                       "more": max(0, len(all_) - len(feat))})
    for pid, (name, env, prov, prefix, region) in API_PROVIDERS.items():
        if not os.environ.get(env):
            continue
        all_ = _catalog_models(prov, prefix)
        feat = _claude_api_featured(all_) if pid == "anthropic" else _featured(all_, family=OWN_FAMILY.get(pid))
        groups.append({"id": pid, "name": name, "kind": "api", "region": region, "detail": "API key",
                       "models": [_row(m, pretty(m), "Default" if i == 0 else "") for i, m in enumerate(feat)],
                       "more": max(0, len(all_) - len(feat))})
    if local:
        groups.append({"id": "local", "name": "On this computer", "kind": "local", "region": "", "detail": "Ollama, private",
                       "models": [_row(m, m.split("/", 1)[-1]) for m in local], "more": 0})
    return groups


def all_models(provider_id: str) -> list[dict]:
    """Every catalogued model of one connected provider, for "More models"."""
    from . import auth

    if provider_id == "chatgpt" and auth.chatgpt_status():
        return [_row(m, pretty(m)) for m in _catalog_models("chatgpt", "chatgpt/")]
    if provider_id in API_PROVIDERS:
        name, env, prov, prefix, _ = API_PROVIDERS[provider_id]
        if os.environ.get(env):
            return [_row(m, pretty(m)) for m in _catalog_models(prov, prefix)]
    return []


def is_allowed(model: str, groups: list[dict] | None = None) -> bool:
    """May a chat use this model string? Only models of connected providers (featured or in the full list)."""
    if not model or len(model) > 200 or model.startswith("-") or any(c.isspace() for c in model):
        return False
    groups = picker() if groups is None else groups
    if any(model == r["value"] for g in groups for r in g["models"]):
        return True
    if model == "claude-code" and any(g["id"] == "claude" for g in groups):
        return True  # older saved choice: your plan's default Claude model
    return any(model in {r["value"] for r in all_models(g["id"])} for g in groups if g["more"])


def flat(groups: list[dict]) -> list[tuple[str, str]]:
    """(value, label) pairs, for code that wants a simple list."""
    return [(r["value"], f"{r['label']} ({g['name']})") for g in groups for r in g["models"]]
