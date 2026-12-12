# Argus architecture

This guide explains how Argus is put together: what each module does, how a request flows through it, where data
lives, and where the security checks sit. Read it before changing code. Module and function docstrings in the source
go into more detail; this page is the map.

- [The big picture](#the-big-picture)
- [How a chat turn works](#how-a-chat-turn-works)
- [How a teammate run works](#how-a-teammate-run-works)
- [Modules](#modules)
- [The web app](#the-web-app)
- [Data and storage](#data-and-storage)
- [Security layers](#security-layers)
- [Model catalog](#model-catalog)
- [Tests](#tests)
- [Extending Argus](#extending-argus)

---

## The big picture

```
            you
             │
   ┌─────────┼──────────────┬──────────────┬──────────────┐
   │         │              │              │              │
 web app   terminal     Claude Code     OpenAI API     Python
 (webapp)   (cli)       (mcp_server)      (api)       (Agent)
   │         │              │              │              │
   └─────────┴──────┬───────┴──────────────┴──────────────┘
                    │
                 agent.py  ── the agent loop: model ⇄ tools, with a policy check before every tool call
                    │
       ┌────────────┼──────────────┬──────────────┐
       │            │              │              │
    skills.py   security.py    sandbox.py      store.py
    (tools)     (policy,        (code runs     (encrypted
                 redaction,      isolated)      storage)
                 audit)
                    │
   team.py ── teammates on schedules ── business.py (approvals, tasks, CRM, email)
                    │                     connectors.py (GitHub, Stripe, Slack, calendar)
                    │                     social.py (Reddit, HN, X, Facebook/Instagram)
                 reports.py (every report, forever, searchable)
```

Every entry point builds the same `Agent`, so the same tools, policy, memory and audit log apply whether you use the
web app, the terminal, Claude Code or the API.

---

## How a chat turn works

1. **Entry.** The web app's `POST /api/chat` (or the CLI, API, MCP server) receives your message, the chosen model,
   persona, effort and attachments. The web app checks the model with `models.is_allowed` (only connected providers).
2. **Agent.** `Agent(cfg, approver)` is created. `Agent.system()` builds the system prompt from the persona
   (`personas.py`), your profile and memories (`personal.py`), a purpose chat's instructions if any, and the list of
   agent skills (`agentskills.py`).
3. **Backend.** `Agent.chat()` picks one of two backends:
   - **LiteLLM** (`_chat_litellm`): any API or local model. Argus sends the tool schemas from `skills.tool_schemas()`,
     streams the answer, and runs each tool call itself.
   - **Claude Code** (`_chat_claude_code`): runs `claude -p` with the Argus MCP server attached. Claude Code's own
     file, shell and web tools are disabled, so every tool goes through Argus. Approvals reach you through the
     approval bridge (`bridge.py`).
4. **Policy check.** Before any tool runs, `security.decide(tool, args, cfg, tainted)` returns `allow`, `ask` or
   `deny` based on the tool's risk class, your policy and whether untrusted content is in the conversation. `ask`
   goes to the approver (an inline card in the web app, a prompt in the terminal).
5. **Tool.** The tool runs. Output from the outside world is fenced and marks the conversation as *tainted*.
   Secrets in arguments and outputs are redacted by `security.redact`.
6. **Audit.** Every decision is written to the hash-chained audit log.
7. **Stream.** Events (`text`, `tool`, `approval`, `error`, ...) stream back to the UI as server-sent events. The
   conversation is saved encrypted.

## How a teammate run works

1. **Trigger.** The scheduler in `team.py` (the 24/7 service or `argus team start`) finds a teammate whose schedule is
   due, or a queued task in `business.tasks()`.
2. **Brain.** `team.pick_brain(agent)` chooses the teammate's model, skipping one that is resting at a usage limit
   (`limits.py`), and optionally falling back to another connected brain.
3. **Run.** `team.run_agent()` creates a `TeamAgent` with the role's mission, routine, tools and the company profile.
   Its approver is `_deferred_approver`: nobody is watching, so outward-facing actions are queued in Approvals
   (`business.outbox_add`) instead of running, and minor requests (memory, profile, images) are declined on the spot.
   Code runs in the sandbox only if nothing untrusted is in the conversation.
4. **Hand-offs.** A teammate can `delegate` to another (max 3 hops, 5 per run).
5. **Goals.** If the task belongs to a goal, its model use is tagged with the goal (budgets), and with review on its
   drafts are held (`review` status) until `goals.tick()` has the reviewer approve them.
6. **Report.** The final answer becomes a run report in `reports.py`, appears in the teammate's chat thread and on the
   Board, and stays searchable forever.
7. **Approval.** When you approve an item, `business.approve()` performs it exactly once (atomic status change).

---

## Modules

All modules live in `argus/`.

| Module | Lines | What it does |
|---|---:|---|
| `__init__.py` | ~10 | Version, and `LITELLM_LOCAL_MODEL_COST_MAP` so LiteLLM never downloads its price list on import |
| `config.py` | ~120 | Settings: defaults ← `~/.argus/config.yaml` (or `$ARGUS_CONFIG`) ← environment. Never reads the current folder |
| `store.py` | ~170 | Encrypted store (Fernet). Key in the OS keychain or a 0600 file. Atomic writes, file locks, key rotation |
| `security.py` | ~330 | Risk classes (`TOOL_RISK`), `decide()`, taint escalation, SSRF-safe `safe_get()`, `redact()`, audit log |
| `sandbox.py` | ~200 | Runs model-written code in Docker, macOS Seatbelt or Linux bubblewrap, with no network and resource limits |
| `agent.py` | ~400 | The agent loop and its two backends (LiteLLM, Claude Code) |
| `bridge.py` | ~60 | Local HTTP bridge so Claude Code's permission prompts reach you |
| `skills.py` | ~640 | Every chat tool as a typed, documented Python function decorated with `@skill` |
| `personal.py` | ~160 | Profile, memories (SQLite FTS5 ranking), feedback, your knowledge base |
| `personas.py` | ~70 | Built-in personas and your own |
| `agentskills.py` | ~400 | Installs and loads Anthropic's open-source agent skills, pinned to a reviewed commit |
| `documents.py` | ~410 | PDF, Word, Excel and PowerPoint output from markdown, without running model code |
| `models.py` | ~210 | Model picker: connected providers, featured models, full catalogs, `is_allowed()` |
| `auth.py` | ~180 | Signing in to brains: Claude Code status (cached), ChatGPT device login, API keys, Ollama |
| `limits.py` | ~190 | Detects subscription and rate limits, parses reset times, pauses and resumes |
| `team.py` | ~1260 | Roles, teams, schedules, runs, hand-offs, the 24/7 service, uptime checks |
| `business.py` | ~1040 | Company profile, approvals outbox, task queue, CRM, email (IMAP/SMTP), authority levels |
| `connectors.py` | ~1080 | GitHub (including the coding teammate's sandboxed clones and PRs), Stripe, Slack, calendar |
| `social.py` | ~1090 | Reddit, Hacker News, X, Facebook and Instagram, payment links, community scouting |
| `reports.py` | ~320 | Run reports (encrypted, one file per month), search, teammate threads, unread counts |
| `cli.py` | ~580 | The `argus` command and its subcommands |
| `mcp_server.py` | ~100 | All skills as an MCP server (stdio) for Claude Code and other MCP clients |
| `api.py` | ~150 | OpenAI-compatible API (`argus-api`) with a bearer token |
| `webapp/server.py` | ~1430 | FastAPI backend of the web app |
| `runtime.py` | ~150 | Everything that differs between macOS, Linux, Windows and the desktop app: file locks, detached processes, killing a process tree, opening the browser, and which command starts Python, the CLI or the MCP server |
| `browser.py` | ~400 | The browser tools agents use, as BIP clients; `review()` feeds `security.decide` the element an action targets (never starting a browser) |
| `graph.py` | ~650 | The Personal Intelligence Graph: typed entities with identity by name, alias, email or domain; typed relations; provenance on everything; incremental `sync()` from CRM, memories, notes, reports, browsing and chats; `learn()` extraction with the helper model; your corrections (edit, merge, delete, unlink) that later syncs respect; the `graph_*` agent tools |
| `bip/engine.py` | ~800 | BIP's core on async Playwright: sessions with leases, handoff, pause and take-over, suspend/resume and crash recovery from saved state, encrypted profiles, capacity limits, recording, replay, observation modes, live frames (CDP screencast), metrics and per-agent metering |
| `bip/host.py` | ~300 | The one browser host per install: REST + WebSocket on 127.0.0.1 with a token; started on demand, stops when idle |
| `bip/client.py` | ~200 | The SDK (tools, web app, your scripts); starts the host under a lock so there is only ever one |
| `bip/policy.py` | ~180 | Network guard, allowed/blocked/ask site lists, download rules, card detection, the "asks first" rules |
| `goals.py` | ~730 | Long-running goals: a planned list of steps, a checkpoint saved after every step, budgets (runs, hours, model spend), waits (hours, approvals, an email from someone), review by another teammate with drafts held until approved, temporary teams; `tick()` advances them from the daemon |
| `watches.py` | ~480 | Monitoring: page, news, web search, inbox and graph watches; diffs against the last check; relevance scoring from the graph, goals and company profile (plus the helper model); alerts that become graph events or goals |
| `evidence.py` | ~400 | Claims (subject, attribute, value) with sources; confidence from independent sources weighted by kind; conflict detection with number and synonym normalisation; your confirm/reject; extraction from reports and notes |
| `skillfactory.py` | ~350 | Drafts skills from a run, a browser recording, a description or feedback; tests the helper script in the sandbox; installs only after approval through the outbox |
| `router.py` | ~290 | Model routing: cheap/strong/local tiers per kind of work, privacy modes, cooldown of failing models, fall-back, and metering of calls, tokens and cost per day, model, kind and goal |
| `learning.py` | ~400 | Learning from outcomes: records your approvals, edits and rejections; distils lessons (heuristics plus a private-routed model, links dropped) into each teammate's prompt; approval rates per brain for the router; word feedback per watch for scoring |
| `vectors.py` | ~330 | Semantic memory: an encrypted vector index (float16) over memories, notes, graph and reports, synced incrementally by hash; embeddings from a local Ollama model, your `embedding_model`, or a built-in hashed embedding; hybrid search with reciprocal rank fusion |
| `briefing.py` | ~430 | Daily and weekly briefing (calendar, meeting prep from graph/evidence/reports/CRM/goals, needs-you, deadlines and risk, alerts, conflicts, team activity), free hours, the daemon schedule and the `briefing` / `meeting_prep` tools |
| `desktopctl.py` | ~560 | Native desktop app control: macOS via System Events (JXA), Windows via UI Automation (PowerShell), basic Linux via xdotool; settings, always-blocked apps, allow/block lists, and `review()` for `security.decide` |
| `desktop.py` | ~150 | Entry point of the desktop app; the same executable also acts as the CLI, the MCP server and the sandbox's Python |

---

## The desktop app

The downloads (`.dmg` for Mac, `Argus-Windows-Setup.exe`, `.AppImage` for Linux) are one PyInstaller bundle of the
same code, with Python and every dependency included (`packaging/argus.spec`). A bundle has no separate `python`,
`argus` or `argus-mcp` programs, so the app's own executable plays every role, chosen by its first argument:

| Started as | Acts as |
|---|---|
| `Argus` (double-click) | the app: starts the web server on a background thread (port 7860) and shows it in a native window (pywebview: WebKit on macOS, WebView2 on Windows, GTK/Qt on Linux) signed in with a one-time link, with a menu bar whose items call the web app's own functions through `run_js` (never `eval`, which the CSP forbids). Closing the window ends the process. No native window possible: falls back to the browser. If Argus already runs, the window opens on the sign-in page |
| `Argus --argus-playwright install chromium` | Playwright's installer (`argus browser install`) |
| `Argus team start`, `Argus doctor`, … | the `argus` CLI (background team runs start this way) |
| `Argus --argus-mcp` | the MCP server that Claude Code talks to |
| `Argus --argus-python -I -` | a Python interpreter, used by the Seatbelt and bubblewrap sandboxes and the resource-limit shim |

`runtime.py` hides these differences, so the rest of the code asks `runtime.python_cmd()` or
`runtime.argus_cmd("team", "start")` and works the same from source or from the app. Apps opened from Finder or the
Start menu get a minimal `PATH`, so `runtime.gui_path()` adds the usual places for `claude`, `docker` and `ollama`.

**Building.** `python packaging/build.py` builds the download for the computer it runs on. The release workflow
(`.github/workflows/release.yml`) does it on GitHub's machines for all four targets when a `vX.Y.Z` tag is pushed,
runs `packaging/smoke.py` against each build (Python mode, documents, CLI, MCP server, web app), then publishes them
with SHA-256 checksums. The README links use `/releases/latest/download/<file>`, so they always point at the newest
release.

**Windows.** File locks use `msvcrt` instead of `fcntl`, background processes get their own process group, a timed-out
sandbox is stopped with `taskkill /T`, and the code sandbox is Docker only. The app runs in UTF-8 mode on every
platform.

---

## The web app

`argus-web` starts `webapp/server.py` with uvicorn on `127.0.0.1:7860`.

**Backend** (`server.py`):
- *Access control middleware:* Host allow-list, same-origin `Origin` check and an `X-Argus` header on every
  state-changing request, session cookie (`HttpOnly`, `SameSite=Strict`, `Secure` behind HTTPS), strict CSP and other
  security headers, no-cache on the HTML. Only `/login`, `/api/login`, `/api/login/info`, `/auth/magic`, the
  favicon and the login assets are public.
- *Sign-in:* a one-time magic link printed in the terminal, or your password. First run asks you to choose one
  (`/api/password/setup`, works once). Failed logins are rate-limited.
- *State:* `/api/state` returns everything the UI needs at start: providers and models, persona, effort, profile,
  sandbox, menu, counts.
- *Chat:* `/api/chat` streams agent events; inline approvals resolve through `/api/approve`.
- *Team, Board, Approvals, Leads, Connections, Reports:* one group of endpoints each, all thin wrappers over the
  modules above.
- *Menu:* `/api/menu` stores your sidebar (validated by `_clean_menu`: built-ins can be hidden, never lost).

**Front end** (`webapp/static/`), plain JavaScript with no build step:

| File | Role |
|---|---|
| `index.html`, `app.css` | Layout, themes (light/dark follow the system), all styles |
| `app.js` | Core: helpers (`h`, `api`, `modal`, `toast`), chat, streaming, model picker, onboarding, first-run password |
| `team.js` | Team page, teammates, Approvals, Leads, Connections, Activity, teammate chats |
| `board.js` | The Board (To do, Working, Needs you, Done) |
| `menu.js` | Your own sidebar menu and the Customize menu editor |
| `login.html`, `login.js`, `login.css` | Sign-in page |
| `vendor/` | Pinned marked, DOMPurify and highlight.js (see `NOTICE`). Model output is always sanitised |
| `favicon.svg` | The animated owl logo (SVG SMIL, so it works under the strict CSP) |

---

## Data and storage

Everything lives in `~/.argus` (or `$ARGUS_DATA_DIR`), folder mode `0700`, files `0600`.

| File | Content |
|---|---|
| `config.yaml` | Your settings (plain YAML, no secrets needed) |
| `*.enc` | Encrypted JSON documents: profile, memories, prefs, secrets, sessions, conversations, team, outbox, CRM, ... |
| `audit.log` | Encrypted, hash-chained audit entries |
| `archive_YYYY-MM.enc` | Encrypted run reports, one file per month, never trimmed |
| `workspace/` | The sandbox's working folder (plain files you can open) |
| `chatgpt/` | LiteLLM's ChatGPT token (only if you use the ChatGPT route) |

`Store.put/get/update` read and write whole documents atomically (temp file + rename) under a file lock, so the web
app, the team service and the CLI can run at the same time.

---

## Security layers

Each layer stands on its own, so one failing doesn't expose the rest. Full threat model: [SECURITY.md](../SECURITY.md).

1. **Policy** (`security.decide`): every tool has a risk class (`read`, `net`, `exec`, `persist`, `egress`).
   Unknown tools count as `exec`. Your policy maps classes to allow/ask/deny.
2. **Taint tracking:** once outside content (web, email, files) is in a conversation, `exec`, `persist` and `egress`
   tools always ask.
3. **Fencing:** outside content is wrapped and the model is told never to follow instructions inside it.
4. **Sandbox** (`sandbox.py`): code runs with no network, only the workspace mounted, a clean environment and CPU,
   memory, file-size and time limits. Limits are applied by a small exec'd shim, never in a `preexec_fn` (that
   crashed children on macOS).
5. **Network guard** (`security.safe_get`): only public http(s); private, loopback and metadata addresses blocked on
   every redirect.
6. **Secrets:** `redact()` on tool input and output; secret paths (`.ssh`, `.aws`, `.env`, keychains, browser
   profiles) are never readable.
7. **Storage:** encryption at rest, key in the keychain, `argus rotate-key`, `argus wipe`.
8. **Audit:** tamper-evident log; `argus audit --verify` checks the chain.
9. **Approvals:** anything that leaves your computer waits for you; approving is atomic.
10. **Web app:** loopback by default, strict headers and CSP, CSRF defences, rate-limited sign-in.

---

## Model catalog

`models.py` builds the brain menu from LiteLLM's bundled model list, so new models arrive with LiteLLM updates.

- **Providers:** Claude and ChatGPT subscriptions, every API provider in `API_PROVIDERS` that has a key (including
  DeepSeek, Qwen, Kimi, GLM, MiniMax, Doubao and Tencent), and local Ollama models.
- **Featured models:** the newest general-purpose models of the provider's own family (`OWN_FAMILY`), without dated
  snapshots, previews or special-purpose variants (`_NOT_FEATURED`). The rest sit behind "More models".
- **Claude subscription:** the Claude Code aliases `opus`, `sonnet`, `fable`, `haiku`, labelled with the newest
  catalogued version (for example "Opus 5.5").
- **Effort:** `low` to `max` goes to `claude --effort`; other providers get `reasoning_effort` (xhigh/max → high).
- **Safety:** `is_allowed()` only accepts models of connected providers and rejects anything that looks like a flag.

---

## Tests

`tests/` holds about 200 tests, run with `pytest`. `conftest.py` gives every test an isolated data folder and a
file-based key, so tests never touch your real `~/.argus` or keychain.

| File | Covers |
|---|---|
| `test_security.py` | Policy matrix, taint, SSRF, redaction, sandbox escapes, audit chain, injection end to end |
| `test_team.py` | Roles, schedules, runs, hand-offs, approvals rules, authority levels |
| `test_growth.py` | CRM, outreach limits, community scouting, usage limits and fallback brains |
| `test_connectors.py` | GitHub, Stripe, Slack, calendar, the coding teammate's safety rules |
| `test_webapp.py` | Sign-in, CSRF, every route needing auth, password setup, Board, menu, model picker |
| `test_agentskills.py` | Skill installation, pinning and licence filtering |

Docker-only sandbox tests are skipped when Docker isn't running.

---

## Extending Argus

**A new tool (skill):**
1. Add a function to `skills.py` with type hints and a docstring with an `Args:` section; decorate it with `@skill`.
2. Give it a risk class in `security.TOOL_RISK`. Anything that sends data out is `egress`.
3. Add a test, run `pytest`. The tool now appears in chat, the MCP server, the API and the terminal.

**A new provider:** add it to `models.API_PROVIDERS` (name, key variable, LiteLLM provider, prefix, region) and,
if its family name differs from the provider, to `OWN_FAMILY`. The onboarding key form picks it up automatically.

**A new teammate role:** add it to `team.ROLES` with title, mission, routine, schedule, department and tools.
Outward-facing tools must queue in Approvals.

**A new connection:** add the client to `connectors.py` (fixed API host, token from the encrypted store, never sent
to a model), its card to `team.js`, and tests that check what needs approval.
