#!/usr/bin/env bash
# One-time setup: venv + deps, optional local model, optional Claude Code registration.
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-$(command -v python3.12 || command -v python3.11 || command -v python3)}"
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.lock     # pinned, audited versions
.venv/bin/pip install -q --no-deps -e .
mkdir -p ~/.argus && chmod 700 ~/.argus
[ -f ~/.argus/config.yaml ] || { cp argus.example.yaml ~/.argus/config.yaml; chmod 600 ~/.argus/config.yaml; }
echo "✓ installed. Config: ~/.argus/config.yaml"
.venv/bin/argus skills install || echo "ℹ Couldn't fetch the agent skills now; Argus retries on first start (needs git)."

if command -v docker >/dev/null && docker info >/dev/null 2>&1; then
  echo "Building the code sandbox image (Docker/Colima)..."
  docker build -q -t argus-sandbox:latest sandbox >/dev/null && echo "✓ sandbox image argus-sandbox:latest"
else
  echo "ℹ No running Docker. Code will use the OS sandbox. For the strongest isolation: colima start (or Docker Desktop), then re-run."
fi
if command -v ollama >/dev/null && [ "${SKIP_OLLAMA:-}" != 1 ]; then
  read -r -p "Pull local model qwen3:4b (2.5 GB) for offline use? [y/N] " a
  [[ "$a" =~ ^[Yy] ]] && ollama pull qwen3:4b
fi
if command -v claude >/dev/null; then
  read -r -p "Register argus skills with Claude Code (all projects)? [y/N] " a
  if [[ "$a" =~ ^[Yy] ]]; then
    claude mcp add argus --scope user -- "$PWD/.venv/bin/python" -m argus.mcp_server
    mkdir -p ~/.claude/skills && cp -R .claude/skills/argus ~/.claude/skills/
    echo "✓ Claude Code: tools mcp__argus__* + skill 'argus' installed"
  fi
fi
echo
.venv/bin/argus doctor || true
echo
echo "Next: $PWD/.venv/bin/argus profile setup"
echo "Run:  $PWD/.venv/bin/argus          (terminal chat)"
echo "      $PWD/.venv/bin/argus-web      (browser UI, http://127.0.0.1:7860)"
echo "      $PWD/.venv/bin/argus-api      (OpenAI-compatible API, http://127.0.0.1:8765/v1)"
