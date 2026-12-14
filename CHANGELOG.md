# Changelog

All notable changes to Argus are listed here. The format follows [Keep a Changelog](https://keepachangelog.com),
and versions follow [Semantic Versioning](https://semver.org): `MAJOR.MINOR.PATCH`. Before 1.0, minor versions may
include breaking changes.

## [Unreleased]

### Added
- **Commands without an AI:** Argus understands everyday requests in English, Bangla and Banglish with no model
  (dates, periods, amounts, invoice lines, names), runs what it is sure of through the usual approvals, answers
  offline when no AI can be reached, asks for anything missing, and learns phrasings the AI handled. Settings
  `understand`, `understand_learn`, `date_order`.
- **Add Argus to your product** ([docs/EMBEDDING.md](docs/EMBEDDING.md)): apps can describe their MCP tools for the
  offline engine with `_meta["argus/intent"]`, and subscribed repositories get an `argus-updated` event when `main`
  passes its tests (`ARGUS_DOWNSTREAM_REPOS`, `ARGUS_DOWNSTREAM_TOKEN`).

## [0.5.0] - 2026-12-13

### Added
- **Sign in to connected apps (OAuth):** remote MCP servers that need your account (Notion, Linear, Atlassian and
  more) now work: press **Sign in** on the app's card, approve Argus on the app's own page, and you're back with it
  connected. Argus registers itself (or uses your own OAuth app), uses PKCE, stores the tokens encrypted and refreshes
  them; **Sign out** forgets them. In a terminal: `argus mcp login <name>` and `argus mcp logout <name>`. Notion is
  now the hosted server; Linear and Jira/Confluence are in Popular apps.
- **App directory:** search the official MCP Registry from **Settings > Connected apps**. Each result shows its
  publisher (✓ when they proved they own the domain) and opens the add form filled in, with the keys it needs as fields.
- **Recipes** (Board > Recipes): save automations of a few steps, each done by a teammate and handing its result to
  the next. Describe one and press **Plan it**, or build it by hand; run it now or on a schedule; each run can notify
  you, email you and update a shared page. The assistant can list and start recipes.
- **Shared pages:** turn a report (Drive > Share as page) or a recipe's latest result into a web page behind an
  unguessable link: no scripts, nothing loaded from other sites. Turn pages off, make a new link, download them as
  one `.html` file or delete them in **Settings > Shared pages**.
- **Shared team mode:** invite people in **Settings > People** with a one-time link. Roles (admin, member, viewer)
  are enforced by the server; members can be allowed to approve what the team sends out. Each person has their own
  password and private chats, and nobody but you gets your personal side (profile, memory, notes, inbox, calendar,
  knowledge graph, local files, desktop, browser logins), in chats or in jobs they give teammates. Approvals and
  sign-ins are logged with who did them.

### Changed
- **Phones and small windows:** Settings opens each section full screen with a back button (before, tapping a
  section opened it below the bottom of the screen). Dialogs rise from the bottom as a sheet. The app uses the
  screen's visible height, so Safari's toolbar no longer covers the message box, and tapping a text box no longer
  zooms an iPhone in. Copy, feedback and delete buttons show on touch screens, and tab rows scroll sideways.
- **Readable work:** Board cards show the step a teammate is on ("Research the top 5", with the goal and step number)
  instead of the instructions it was given. A review reads "Review: approved. ..." instead of "APPROVE". Chat steps
  show plain tool names ("Send email", "Notion: search pages").

### Fixed
- Escape closes the top dialog when two are open; dialogs have a labelled close button.
- "1 sources" now reads "1 source", and a blocked step reads "Blocked: searching the web".

## [0.4.3] - 2026-12-13

The 0.4.2 downloads had the right code but still called themselves 0.4.1; 0.4.3 is the same features with the right
version number (and the first version that updates itself).

### Added
- **Automatic updates for the desktop app:** Argus checks GitHub for a new release now and then, shows a bar when one
  is out, and on **Update now** downloads the file for your computer, verifies it against the release's
  `SHA256SUMS.txt`, installs it (macOS: replaces Argus.app; Windows: silent installer; Linux: replaces the AppImage),
  restarts the 24/7 team service if you use it, and reopens. **Settings > General > Updates**: tell me (default),
  install automatically (downloads in the background, installs when you quit), or don't check. A download that doesn't
  match its checksum is never installed; installing is only possible from this computer; your data is never touched.
- **Connected apps (MCP):** connect Argus to any MCP server, so your assistant and teammates can use Notion, GitHub,
  Stripe, Airtable, Linear, databases and thousands of other apps. Add one in **Settings > Connected apps** (pick a
  popular app, fill in a form, or paste the `mcpServers` JSON from the server's instructions) or with `argus mcp add`.
  Local servers (`npx`, `uvx`, any command) and remote ones (an https URL, with headers such as a bearer token) both
  work. Each tool becomes `mcp__<app>__<tool>`; tools the server marks read-only run freely, anything else asks you
  first unless you set the app to "Run without asking" (it still asks after untrusted content) or "Read only". Turn
  single tools off, check the connection and read the server's log. Tokens are encrypted, scrubbed from tool output
  and refused in tool arguments; tool output is fenced as untrusted; local servers can only be added from this
  computer, and get a minimal environment, never Argus's own.

## [0.4.1] - 2026-12-12

### Fixed
- **Windows:** the app no longer crashes on start (it printed an emoji to a console that can't show one), and saving
  works (no `os.fchmod` before Python 3.13; temporary files are closed before they're renamed or removed).
- **Intel Macs:** the download builds again (the newest cryptography and onnxruntime ship no Intel Mac builds, so Intel
  Macs use the last ones that do).
- Release builds publish whatever built, so one platform can't hold back the others; build and test failures are
  readable on GitHub without signing in.

### Added
- A website: https://masterbase-creator.github.io/argus/

## [0.4.0] - 2026-12-12

### Added
- **Notifications that look like Argus** on every system: native macOS notifications posted by Argus.app (its icon,
  listed under System Settings > Notifications), Windows toasts under the Argus app id, and Linux notifications with
  the Argus icon. They used to show Script Editor's icon on a Mac.
- **Drive**: every report, document and chat attachment in one place, grouped by project, goal, teammate or type,
  with search, a report viewer and "Add files" (saved to your output folder so teammates can find them).
- **Settings page**: profile, company and connections, data-key storage, daily briefing, models, learning, memory,
  knowledge graph, evidence, watches, skills, browser and desktop apps, in one place.
- **Write your own skills** in Settings → Skills (or upload a SKILL.md / .zip); `POST /api/skills`.
- **Browser settings**: which browser (your installed Chrome by default), sessions at once (10 by default, up to 30),
  "Sign in to a site" once for every teammate, and an option to let teammates with full authority use the browser
  unattended.
- **No keychain prompt when Argus opens**: the data key moves into a keychain item the app creates itself (macOS
  never prompts a program for its own items; after an update it asks once), Argus's processes share the unlocked key
  over a private socket only the same program can use (`argus/keyagent.py`), and you can keep the key in a
  protected file instead (Settings → Security).

### Changed
- The sidebar is for your work: Chat, Team, Board, Approvals and Drive. Goals, Today and Alerts are tabs on the Board;
  the Graph, Autopilot settings and the Browser moved to Settings (the browser still opens by itself when an agent
  uses it). Menus saved by older versions are moved over once.
- The account area is one compact button with a menu (profile, memory, settings, security, theme, sign out, quit).
- The tool picker shows plain names grouped by kind (Research, Browser, Documents, Social…), with a group toggle.
- Reddit search without an account: Reddit now refuses most apps that don't sign in, so Argus says so plainly and
  falls back to finding Reddit threads through web search. Connect a Reddit app for full access.

### Fixed
- **Windows: Argus couldn't save anything** (`os.fchmod` doesn't exist there before Python 3.13, and a temporary
  file was removed while still open). Saving now works on Windows, and retries when another process briefly holds
  the file.
- The sidebar no longer pushes the account button off short windows.
- After an update the app could keep running the previous version's cached scripts; pages now load versioned files.
- App branding: the Mac app's name, version, category and copyright in Finder; the Windows installer's publisher,
  support links and uninstall icon; taskbar grouping on Windows; the Linux desktop entry; PNG and touch icons.
- **BIP, the Browser Infrastructure Platform**: one browser host per install (`argus/bip/`) that the chat, every
  teammate and your scripts share. Sessions with leases and handoff between agents, pause and take-over from the new
  **Browser** page (live view, click and type into the page yourself), suspend/resume and crash recovery from saved
  state, encrypted sign-in profiles, capacity limits with queueing, recording with per-step screenshots, replay
  (stops before anything that needs your OK), observation modes (accessibility, text, DOM, screenshot, network,
  console, combined), metrics and per-agent usage metering, Firefox and WebKit engines, REST + WebSocket API and a
  Python SDK. New tools `browser_session` and `browser_observe`; `argus bip status|sessions|usage|stop`.
- `browser:` config section: allowed, blocked and "always ask" sites, extra "ask first" words, download rules.
- **Personal Intelligence Graph** (`argus/graph.py`) and the **Graph** page: people, companies, projects, documents,
  sites, facts and events with typed connections and sources, fed by the CRM, memories, notes, team reports,
  browsing and your chats (plus "Learn from chats" with the helper model). Browse, search, see a connection map, and
  correct it: edit, merge, link, unlink, delete (never re-added). Tools `graph_search`, `graph_about`, `graph_path`,
  `graph_remember` for the chat and every teammate.
- **Autopilot** page and engine:
  - **Goals** (`argus/goals.py`): objectives planned as steps and worked through by the daemon for days, with a
    checkpoint after every step, budgets (runs, hours, model spend), waits (hours, your OK, an email from someone),
    pause/resume/cancel/skip/re-plan, and Goal cards on the Board. Tools `start_goal`, `goal_status`.
  - **Dynamic teams and review**: a goal can form a temporary team, retired when it ends; with review on, another
    teammate checks each step and its drafts are held until approved, or sent back once with feedback.
  - **Watches** (`argus/watches.py`): pages, news, web searches, inbox and graph, scored for relevance to your graph,
    goals and company; alerts notify you and can become goals. Tools `watch_create`, `watch_alerts`.
  - **Evidence** (`argus/evidence.py`): claims with sources, confidence and conflicts, extracted from reports and
    notes; confirm or reject. Tools `evidence_for`, `check_claims`; Evidence on reports and in the graph.
  - **Skill factory** (`argus/skillfactory.py`): skills from a run, a browser recording, a description or feedback,
    tested in the sandbox and installed after your approval. Tool `draft_skill`; "Save as skill" on reports and in
    the Browser.
  - **Model router** (`argus/router.py`, `router:` config): cheap/strong/local tiers by kind of work, privacy modes,
    rest for failing models, fall-back, and usage and cost per model, kind and goal. The helper model now goes
    through it, and a team run that fails retries once on another brain when fall-back is on.
- **Learning from outcomes** (`argus/learning.py`, Autopilot → Learning): your approvals, edits and rejections become
  lessons in each teammate's instructions (edit, switch off or add your own), approval rates per brain guide the
  router, and dismissed or acted-on alerts tune watch scores.
- **Semantic memory** (`argus/vectors.py`, Autopilot → Memory): search memories, notes, the graph and reports by
  meaning and keywords; local Ollama embeddings or a built-in private embedding; tool `search_everything`.
- **Daily and weekly briefing** (`argus/briefing.py`, Autopilot → Today): meetings with prep from the graph, what
  needs you, goal deadlines and risk against your free hours, hot alerts, conflicts and team activity; tools
  `briefing` and `meeting_prep`; goals get deadlines and an "Add to calendar" file.
- **Desktop app control** (`argus/desktopctl.py`, Autopilot → Apps): read native app windows and click, type, press
  keys, pick menus and take screenshots on macOS and Windows (basic Linux). Off by default, blocked apps, every action
  asks; tools `desktop_*` in the chat only.
- Argus is now positioned as a Personal Digital Workforce + Personal Intelligence Graph.

### Fixed
- Tests never start a real `argus team drain` any more.
- Claude Code's tool server and Argus no longer fight over one Chrome profile: every process is a client of the host.

## [0.3.0] - 2026-12-12

### Added
- **A real browser Argus operates** (`argus/browser.py`, Playwright): opens sites in your Chrome or Edge, numbers
  every link, button and field (frames and shadow DOM included), clicks, types, chooses, presses keys, scrolls, waits,
  uses tabs, downloads files and takes annotated screenshots that vision models also see. 14 tools.
- Browser safety: every request checked against private addresses; consequential clicks, form submits and typing
  after taint ask first; passwords and card numbers are never typed; team runs decline instead of asking.
- `argus browser login [url]` to sign in to sites for Argus yourself; `argus browser install` for Chromium.
- Research, Lead Generation and Assistant teammates can browse.
- **The desktop app has its own window** (WebKit on macOS, WebView2 on Windows) with a menu bar: File, Go (Chat,
  Team, Board, Approvals, Leads), You (Profile, Memory, Knowledge, Skills, Security) and Help. Closing it quits Argus.
- Browser steps in chat have plain-language labels ("Clicked element [3]", "Typed 'owls'").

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

[Unreleased]: https://github.com/masterbase-creator/argus/compare/v0.4.3...HEAD
[0.4.3]: https://github.com/masterbase-creator/argus/compare/v0.4.1...v0.4.3
[0.4.1]: https://github.com/masterbase-creator/argus/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/masterbase-creator/argus/compare/v0.2.0...v0.4.0
[0.3.0]: https://github.com/masterbase-creator/argus/compare/v0.2.0...v0.4.0
[0.2.0]: https://github.com/masterbase-creator/argus/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/masterbase-creator/argus/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/masterbase-creator/argus/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/masterbase-creator/argus/releases/tag/v0.1.0
