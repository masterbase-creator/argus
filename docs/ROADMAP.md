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

All of the above are on the **Autopilot** page (goals, watches, evidence, skill factory, models).

## Still open

- **H, the rest:** operating desktop apps, not only the browser.
- **C, the rest:** a vector index over everything, so the graph and the knowledge base can be searched by meaning.
- **Learning from outcomes:** use which drafts you approved, edited or rejected to tune prompts and model choices
  automatically.
