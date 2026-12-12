# Roadmap

Argus is a **Personal Digital Workforce + Personal Intelligence Graph**. This page lists the larger pieces: what's
built and what's still open. Each piece ships on its own, with tests and docs, and
keeps Argus's rules: it runs on your computer, anything that leaves it waits for your OK, and anything that came from
the web stays marked untrusted.

## Done

| Piece | Where |
|---|---|
| **H. Universal Computer Operator: the browser part** | BIP (`argus/bip/`): shared browser sessions with leases, handoff between agents, live view, pause and take-over, recording and replay, profiles, policy, metering. The **Browser** page. |
| **C. Memory and knowledge: the graph part** | Personal Intelligence Graph (`argus/graph.py`): entities, relations and sources from the CRM, memories, notes, reports, browsing and chats; agent tools; the **Graph** page with corrections. |
| **B. Persistent Autonomous Execution Engine** | Goals (`argus/goals.py`): a plan of steps saved after every step (checkpoint), resumed by the team daemon after a crash, reboot or usage limit; budgets per goal (runs, hours, model spend); waits ("when Priya replies", "in 24 hours", "after my OK"); a goal view and Goal cards on the Board; tools `start_goal`, `goal_status`. |
| **D. Dynamic team formation and review** | A goal can form a temporary team for its work (retired when it ends). Each step can be checked by another teammate: drafts stay held in review until the reviewer approves; "revise" sends the step back once with feedback. |
| **E. Self-Improving Skill Factory** | `argus/skillfactory.py`: turn a finished run, a browser recording or a description into a skill (`SKILL.md` + helper script + test), test it in the sandbox, and install it only after your OK in Approvals. Improve a skill from your 👎 feedback; suggestions from repeated tasks. Tool `draft_skill`. |
| **G. Monitoring and opportunity detection** | Watches (`argus/watches.py`): pages, news, web searches, your inbox and the graph, checked by the daemon. Each change is scored for relevance against your graph, goals and company; alerts can become goals. Tools `watch_create`, `watch_alerts`. |
| **I. Model Intelligence Router** | `argus/router.py`: cheap, strong and local tiers chosen by kind of work; privacy modes (prefer local, local only); failing models rest with a growing cooldown; fall-back across models and brains; usage and cost metered per day, model, kind and goal. |
| **J. Evidence and Truth Engine** | `argus/evidence.py`: claims extracted from reports and notes with their sources, confidence from how many independent sources agree and how strong they are, conflicts flagged, and your confirm/reject. Tools `evidence_for`, `check_claims`; an Evidence section in the graph and on reports. |

| **Learning from outcomes** | `argus/learning.py`: every approval, edit and rejection is recorded; edits and rejection notes become lessons in that teammate's instructions (you can edit, switch off or add your own); approval rates per brain guide the router; dismissed and acted-on alerts tune each watch. |
| **C. Semantic memory** | `argus/vectors.py`: one encrypted vector index over memories, notes and documents, the graph and every report; hybrid search (meaning + keywords); a local Ollama embedding model or a built-in private one. Tool `search_everything`. |
| **Calendar and time awareness** | `argus/briefing.py`: a daily and weekly briefing at your time (meetings with prep from the graph, what needs you, goals with deadlines and risk, hot alerts, conflicts, what the team did); `meeting_prep` for any meeting; goal deadlines with "Add to calendar". |
| **H. Desktop app control** | `argus/desktopctl.py`: read a native app's window as numbered controls, then click, type, press keys, pick menus and take screenshots (macOS Accessibility, Windows UI Automation, basic Linux). Off by default, blocked apps, every action asks. |

All of the above are on the **Autopilot** page (today, goals, watches, evidence, memory, learning, skill factory,
models, apps).

## Still open

- **Voice and mobile:** a phone-friendly Approvals screen with push notifications; voice input in chat.
- **Team analytics:** success rate and cost per finished result for each teammate, and how long goals take.
- **Desktop control on Linux:** reading and clicking controls through AT-SPI (today only windows, typing and keys).
