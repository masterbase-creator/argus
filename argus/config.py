"""Configuration: defaults <- YAML file <- environment variables."""

from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

DEFAULTS: dict = {
    # Main chat model. Any LiteLLM model string, or "claude-code" / "claude-code/<model>".
    #   claude-code                       -> your local Claude Code (subscription), skills via MCP
    #   anthropic/claude-sonnet-5-5       -> Claude API (ANTHROPIC_API_KEY)
    #   xai/grok-4                        -> real Grok via xAI API (XAI_API_KEY)
    #   openai/gpt-5                      -> OpenAI (OPENAI_API_KEY)
    #   ollama_chat/qwen3:4b              -> local Ollama
    #   lm_studio/<model>                 -> local LM Studio
    #   openrouter/<vendor>/<model>       -> OpenRouter
    "model": "ollama_chat/qwen3:4b",
    "persona": "witty",
    "think": False,                  # Think mode -> reasoning_effort
    "reasoning_effort": "medium",
    "max_tool_rounds": 12,
    "temperature": None,
    "api_base": None,                # override endpoint (e.g. remote Ollama / vLLM)
    "ollama_num_ctx": 16384,         # context window requested from Ollama models

    # Helper model used by skills that need an LLM (deep_search query planning, describe_image).
    # null = reuse "model" (unless it's claude-code, then skills fall back to non-LLM behaviour).
    "helper_model": None,
    "vision_model": None,            # null = helper/main model
    # Semantic memory (vectors.py). null = a local Ollama embedding model if installed, else Argus's built-in one.
    # A cloud embedding model sees what it embeds, so it's used only when you set it (never in "local only" mode).
    "embedding_model": None,
    # Native desktop app control (desktopctl.py): off until you turn it on; every action asks you first.
    "desktop_apps": {"enabled": False, "allowed": [], "blocked": []},

    # Image generation ("Imagine"). LiteLLM image model, e.g. "openai/gpt-image-1", "xai/grok-2-image".
    # If unset or failing and pollinations_fallback is true, uses the free pollinations.ai service.
    "image_model": None,
    "pollinations_fallback": False,  # off by default: it sends your prompt to a free third-party service

    # X / Twitter search. With XAI_API_KEY set, uses xAI's native x_search tool; otherwise web search on x.com.
    "xai_search_model": "grok-4-fast",

    # Code execution: always sandboxed (see sandbox.py). run_shell must be opted in.
    "allow_python": True,
    "allow_shell": False,
    "exec_timeout": 60,
    "output_dir": "~/Documents/Argus",   # where agents save PDFs and other documents for you
    "sandbox": "auto",               # auto | docker | seatbelt | bwrap | none
    "sandbox_image": "argus-sandbox:latest",   # built from sandbox/Dockerfile (install.sh does it)
    "docker_context": "colima-argus",  # Argus' own Colima VM (falls back to your default Docker if it is down)
    "docker_context_required": False,  # true = never use your default Docker, only Argus' VM
    "sandbox_memory": "1g",
    "sandbox_cpus": 1,
    "allow_unsandboxed": False,      # never run model-written code without a sandbox unless you set this

    # ---- Security policy (see security.py) ----
    # Per risk class: allow | ask | deny.   read: local lookups   net: reads the internet/files (untrusted output)
    # exec: runs code   persist: changes memory/profile   egress: sends your data to a third party
    "policy": {"read": "allow", "net": "allow", "exec": "ask", "persist": "allow", "egress": "allow"},
    "tool_policy": {},               # per-tool override, e.g. {run_python: allow, generate_image: ask}
    "taint_escalation": True,        # after untrusted content is read, exec/persist/egress tools require approval
    "disabled_tools": [],            # tools to remove entirely
    "file_roots": ["~", "/tmp", "/private/tmp", "/Volumes"],   # folders tools may read (secrets always excluded)
    "mcp_trust_client_approval": True,  # MCP clients like Claude Code ask you before each tool; "ask" tools allowed
    "api_allow_ask_tools": False,    # the HTTP API cannot ask you, so "ask" tools are denied there

    # ---- Personal layer ----
    "auto_memory": False,            # extract lasting facts from YOUR messages after each turn (helper model)
    "save_sessions": True,           # encrypted chat transcripts in ~/.argus/sessions
    "cli_history": False,            # keep a plaintext prompt history file for arrow-up recall

    "data_dir": "~/.argus",
    "personas": {},                  # extra personas: {name: "system prompt"}
    "claude_code": {
        "extra_args": [],            # additional CLI args for `claude -p`
        "allow_builtin_tools": [],   # Claude Code built-ins to allow (they bypass Argus' guards), e.g. ["WebSearch"]
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def config_path() -> Path | None:
    # Deliberately no lookup in the current directory: a cloned repo must not be able to weaken your settings.
    candidates = [os.environ.get("ARGUS_CONFIG"), "~/.argus/config.yaml"]
    for c in candidates:
        if c and Path(c).expanduser().is_file():
            return Path(c).expanduser()
    return None


def load_config(**overrides) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    path = config_path()
    if path:
        cfg = _deep_merge(cfg, yaml.safe_load(path.read_text()) or {})
    env_map = {
        "ARGUS_MODEL": "model",
        "ARGUS_PERSONA": "persona",
        "ARGUS_HELPER_MODEL": "helper_model",
        "ARGUS_IMAGE_MODEL": "image_model",
        "ARGUS_API_BASE": "api_base",
        "ARGUS_DATA_DIR": "data_dir",
    }
    for env, key in env_map.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    for k, v in overrides.items():
        if v is not None:
            cfg[k] = v
    data = Path(cfg["data_dir"]).expanduser()
    for sub in ("", "images", "sessions", "workspace"):
        (data / sub).mkdir(parents=True, exist_ok=True)
        os.chmod(data / sub, 0o700)
    cfg["data_dir"] = str(data)
    return cfg
