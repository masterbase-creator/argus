"""Signing in to a brain, done by YOU through each provider's official flow. Argus never sees your password.

* Claude (subscription)  -> `claude auth login --claudeai`: Anthropic's own browser sign-in. Credentials stay in
                            Claude Code's keychain entry; Argus only uses the `claude` CLI.
* ChatGPT (subscription) -> LiteLLM's device-code flow (unofficial). The token file is kept in ~/.argus/chatgpt
                            (0700, unreadable to Argus' tools and sandbox).
* API keys               -> typed by you, stored encrypted in Argus' store, loaded into this process only.
* Local                  -> Ollama, no sign-in.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from . import runtime, skills

from .models import API_PROVIDERS

# Provider name shown in the app -> the API key variable LiteLLM reads. See models.API_PROVIDERS.
API_KEY_ENV = {name: env for name, env, *_ in API_PROVIDERS.values()}


def default_model_for_env(env: str) -> str | None:
    """The first featured model of the provider that uses this API key variable."""
    from . import models

    for pid, (_, e, prov, prefix, _) in API_PROVIDERS.items():
        if e == env:
            all_ = models._catalog_models(prov, prefix)
            feat = models._claude_api_featured(all_) if pid == "anthropic" else models._featured(all_, family=models.OWN_FAMILY.get(pid))
            return feat[0] if feat else None
    return None


def setup_env(cfg: dict) -> None:
    """Point LiteLLM's ChatGPT token store into Argus' protected folder and load saved API keys."""
    tok = Path(cfg["data_dir"]) / "chatgpt"
    tok.mkdir(parents=True, exist_ok=True)
    os.chmod(tok, 0o700)
    os.environ.setdefault("CHATGPT_TOKEN_DIR", str(tok))
    for env, key in (skills.store().get("api_keys", {}) or {}).items():
        os.environ.setdefault(env, key)


# --------------------------------------------------------------------------- Claude

_CLAUDE: dict = {"at": 0.0, "data": None}
CLAUDE_STATUS_TTL = 60


def claude_status(fresh: bool = False) -> dict:
    """Is the `claude` CLI installed and signed in? Cached for a minute, because the check can take seconds.

    If a check fails (a slow keychain prompt, a timeout), the last good answer is kept instead of hiding Claude.
    With no good answer yet, the result says `unknown` so the UI can still offer Claude.
    """
    exe = shutil.which("claude")
    if not exe:
        return {"installed": False, "loggedIn": False}
    if not fresh and _CLAUDE["data"] and time.time() - _CLAUDE["at"] < CLAUDE_STATUS_TTL:
        return _CLAUDE["data"]
    try:
        out = subprocess.run([exe, "auth", "status", "--json"], capture_output=True, text=True, timeout=20).stdout
        data = json.loads(out[out.find("{"):]) if "{" in out else None
    except Exception:
        data = None
    if not isinstance(data, dict) or "loggedIn" not in data:
        return _CLAUDE["data"] or {"installed": True, "loggedIn": False, "unknown": True}
    res = {"installed": True, **data, "loggedIn": bool(data.get("loggedIn"))}
    _CLAUDE.update(at=time.time(), data=res)
    return res


class LoginFlow:
    """Runs a provider's login command in the background and surfaces its URL / device code to the UI."""

    def __init__(self, cmd: list[str], env: dict | None = None):
        self.lines: list[str] = []
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, env={**os.environ, **(env or {})})
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.append(line.rstrip())

    def wait_for_link(self, seconds: float = 15) -> str:
        end = time.time() + seconds
        while time.time() < end and self.proc.poll() is None and not self.url():
            time.sleep(0.3)
        return self.url()

    def url(self) -> str:
        m = re.search(r"https://\S+", "\n".join(self.lines))
        return m.group(0).rstrip(").,'\"") if m else ""

    def code(self) -> str:
        m = re.search(r"code[^A-Z0-9]*([A-Z0-9]{4}-[A-Z0-9]{4,6})", "\n".join(self.lines), re.I)
        return m.group(1) if m else ""

    def send(self, text: str) -> None:
        """Paste the code the provider shows after sign-in back into the login command."""
        if self.proc.poll() is None:
            self.proc.stdin.write(text.strip() + "\n")
            self.proc.stdin.flush()

    def wait(self, seconds: float = 20) -> bool:
        try:
            self.proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            return False
        return True

    def done(self) -> bool:
        return self.proc.poll() is not None

    def cancel(self):
        if self.proc.poll() is None:
            self.proc.terminate()


def claude_login() -> LoginFlow:
    return LoginFlow([shutil.which("claude") or "claude", "auth", "login", "--claudeai"])


# --------------------------------------------------------------------------- ChatGPT

def chatgpt_status() -> bool:
    f = Path(os.environ.get("CHATGPT_TOKEN_DIR", "")) / "auth.json"
    try:
        return f.is_file() and bool(json.loads(f.read_text()).get("access_token") or json.loads(f.read_text()).get("tokens"))
    except Exception:
        return False


def chatgpt_login() -> LoginFlow:
    code = ("from litellm.llms.chatgpt.authenticator import Authenticator\n"
            "Authenticator().get_access_token()\nprint('ARGUS_CHATGPT_OK', flush=True)")
    return LoginFlow([*runtime.python_cmd(), "-u", "-c", code])


# --------------------------------------------------------------------------- API keys / local

def save_api_key(env: str, key: str) -> None:
    keys = skills.store().get("api_keys", {}) or {}
    if key.strip():
        keys[env] = key.strip()
        os.environ[env] = key.strip()
    else:
        keys.pop(env, None)
        os.environ.pop(env, None)
    skills.store().put("api_keys", keys)


def saved_api_keys() -> list[str]:
    return sorted((skills.store().get("api_keys", {}) or {}).keys())


def ollama_models() -> list[str]:
    try:
        r = httpx.get("http://127.0.0.1:11434/api/tags", timeout=2)
        return [f"ollama_chat/{m['name']}" for m in r.json().get("models", [])]
    except Exception:
        return []


EFFORTS = ("low", "medium", "high", "xhigh", "max")  # `claude --effort`; other providers map xhigh/max to high


def available_brains() -> list[tuple[str, str]]:
    """(model string, label) for the featured models of every connected provider, best first. See models.picker."""
    from . import models

    return models.flat(models.picker())
