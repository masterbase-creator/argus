# Changelog

All notable changes to Argus are listed here. The format follows [Keep a Changelog](https://keepachangelog.com),
and versions follow [Semantic Versioning](https://semver.org): `MAJOR.MINOR.PATCH`. Before 1.0, minor versions may
include breaking changes.

## [0.2.0] - 2026-12-11

### Added
- **Desktop app for Mac (Apple Silicon and Intel), Windows and Linux**: one-click downloads with Python included.
  Double-click and Argus opens in your browser, signed in. Built, smoke-tested and published by GitHub Actions on
  every version tag, with SHA-256 checksums. Download buttons in the README.
- **Windows support**: Argus now runs natively on Windows 10 and 11. The code sandbox there is Docker Desktop.
- Quit Argus (power button, bottom left) in the desktop app.
- App icons for macOS, Windows and Linux.
- Use-case guide (`docs/USE_CASES.md`) for 18 kinds of users, and a "Who uses Argus" table in the README.

### Changed
- Platform differences (file locks, background processes, opening the browser) live in one module, `runtime.py`.
- Tests also run on Windows in CI.

## [0.1.2] - 2026-12-11

### Added
- Screenshots and a demo GIF in the README (sample data).
- `llms.txt`: a short, accurate summary for AI assistants and search tools.
- CI: tests on Linux and macOS with Python 3.12 and 3.13; issue and pull request templates.

### Fixed
- Argus needs Python 3.12 or newer (the pinned dependencies do). The docs and `pyproject.toml` said 3.10.

## [0.1.1] - 2026-12-11

### Added
- Sign-in page helpers on this computer: **Show my password** on the first visit, the exact Terminal command for
  this install with a Copy button, and **Print a new sign-in link** in the terminal. Off for remote access, behind
  proxies and tunnels, rate-limited and audited.

### Fixed
- The sign-in help pointed at `argus-web --show-password`, which shows the wrong password for installs that use
  their own `ARGUS_DATA_DIR`. The page now shows the command for the running install.
- Browsers that had cached the old logo kept showing it. Logo links now carry the version, so an update always
  shows the current logo.

## [0.1.0] - 2026-12-11

First public release.

### Assistant
- Chat with any model: Claude and ChatGPT subscriptions (no API key), API keys for Anthropic, OpenAI, Gemini, xAI,
  Mistral, DeepSeek, Qwen, Kimi, GLM, MiniMax, Doubao, Tencent, Groq and OpenRouter, or local models in Ollama.
- Model picker grouped by provider, with versioned names, featured models, "More models" and an effort level.
- Real-time research: web, news, images, X, DeepSearch with citations, any link or file.
- Code in a sandbox, documents (PDF, Word, Excel, PowerPoint), image generation, Think mode, personas.
- Personal layer: profile, ranked long-term memory, feedback, your own knowledge base, daily briefing.

### Team
- 16 ready-made teammates on schedules, custom teammates and teams, hand-offs, one chat thread per teammate.
- Board: To do, Working, Needs you and Done, filtered by project.
- Approvals for everything that leaves your computer; minor requests from unattended runs are declined, not queued.
- Connections: email, GitHub (coding teammate with sandboxed clones and reviewed PRs), Stripe, Slack, calendar,
  Reddit, X, Facebook and Instagram.
- Usage-limit handling: pause until reset, resume, optional fallback brain.

### Web app
- Local web app with a first-run password setup, magic-link sign-in, light and dark themes.
- Your own sidebar menu: hide, reorder, and add purpose chats, teammates or project boards.
- Animated owl logo.

### Security
- Policy per risk class, taint tracking, fenced outside content, SSRF guard, secret redaction.
- Sandbox: Docker, macOS Seatbelt or Linux bubblewrap, with no network and resource limits.
- Encrypted storage with the key in the OS keychain, key rotation, wipe, hash-chained audit log.
- No telemetry; LiteLLM's model list is read from the bundled copy.
- About 200 security, behaviour and web tests.

[0.2.0]: https://github.com/masterbase-creator/argus/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/masterbase-creator/argus/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/masterbase-creator/argus/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/masterbase-creator/argus/releases/tag/v0.1.0
