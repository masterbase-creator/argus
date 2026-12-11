# Roadmap

Argus is a **Personal Digital Workforce + Personal Intelligence Graph**. This page lists the larger pieces still to
build: what exists today, what's missing and a build order. Each piece ships on its own, with tests and docs, and
keeps Argus's rules: it runs on your computer, anything that leaves it waits for your OK, and anything that came from
the web stays marked untrusted.

## Done

| Piece | Where |
|---|---|
| **H. Universal Computer Operator: the browser part** | BIP (`argus/bip/`): shared browser sessions with leases, handoff between agents, live view, pause and take-over, recording and replay, profiles, policy, metering. The **Browser** page. |
| **C. Memory and knowledge: the graph part** | Personal Intelligence Graph (`argus/graph.py`): entities, relations and sources from the CRM, memories, notes, reports, browsing and chats; agent tools; the **Graph** page with corrections. |

## Still to build

### B. Persistent Autonomous Execution Engine
*Goals that run for days and survive restarts, not just single runs.*
- **Exists:** the team daemon (`team.py`: schedules, a task queue, delegation, a heartbeat, rate-limit back-off,
  `drain`), and Board cards for work in progress.
- **Missing:** goals made of steps, with a plan saved after every step (checkpoints), resuming mid-goal after a
  crash, reboot or rate limit; budgets per goal (time, model spend, actions); waiting on events ("when Priya
  replies"); a clear goal view (plan, done, next, blocked on you).
- **First step:** a `goals` store with a step log and checkpoint, a runner in the daemon that resumes the next step,
  and a Goal card on the Board.

### I. Model Intelligence Router
*The right model for each step, by cost, speed, quality and privacy.*
- **Exists:** the brain picker, per-teammate preferred brains with fall-back (`pick_brain`), a helper model,
  a vision model, and usage-limit detection (`limits.py`).
- **Missing:** routing per step (cheap model for reading and extraction, strong model for planning and writing,
  local model for private data), retry on another model after an error or a limit, and cost/latency tracking per
  model and task, shown on the Team page.
- **First step:** a `router.choose(kind, private=…)` used by the agent loop, `learn()` and the team runner, with a
  `router:` config section and spend tracking.

### G. Autonomous Monitoring and Opportunity Detection
*Argus notices things before you ask.*
- **Exists:** `check_site` / uptime checks, scheduled teammates (leads, inbox, research), the daily brief.
- **Missing:** watches you can set in a sentence ("tell me when a competitor changes pricing", "new RFPs for data
  platforms"), diffing what changed (pages via BIP, searches, the inbox, the graph), and scoring alerts by your
  goals and graph so you only hear about what matters.
- **First step:** `watches` (what, how often, how to check) run by the daemon, with changes stored as graph events
  and an alert in Approvals or the chat. Builds on B (persistence) and the graph.

### J. Evidence and Truth Engine
*Every claim traceable; conflicts surfaced.*
- **Exists:** sourced DeepSearch, untrusted-content fencing and taint tracking, graph provenance.
- **Missing:** claims extracted from reports and answers with their sources, a confidence from source quality and
  agreement, contradictions flagged ("two sources disagree on Northwind's headcount"), and "show me the evidence"
  on any answer or graph fact.
- **First step:** a `claims` layer on the graph (fact + sources + confidence), checked by `graph_remember` and
  report archiving, and an Evidence panel on reports and Graph facts.

### D. Multi-Agent Intelligence and Dynamic Team Formation
*Teams assembled for the job, not only the 16 fixed roles.*
- **Exists:** 16 roles, custom teammates and teams, `design_team(goal)`, delegation, and BIP handoff.
- **Missing:** forming a temporary team from a goal (roles, tools, brains), a shared working board per goal, review
  between agents (one drafts, another checks), and retiring the team when the goal is done.
- **First step:** goal-scoped teams on top of B, with a reviewer step before anything reaches Approvals.

### E. Self-Improving Skill Factory
*Argus writes, tests and improves its own skills.*
- **Exists:** Agent Skills (SKILL.md folders, Anthropic's catalog, your own), sandboxed code, recorded browser
  sessions that can be replayed.
- **Missing:** turning a repeated task or a browser recording into a new skill, testing it in the sandbox against
  examples, versioning it, and proposing improvements from failures and your 👍/👎, always as a draft you approve.
- **First step:** "Save as skill" on a finished run or browser recording that drafts a SKILL.md plus a test,
  runs the test in the sandbox and waits in Approvals.

## Suggested order

1. **B. Execution engine:** everything long-running needs it.
2. **I. Router:** cuts cost and failures for all the rest; small.
3. **G. Monitoring:** uses B and the graph; the most visible new value.
4. **J. Evidence:** makes the graph and reports trustworthy.
5. **D. Dynamic teams:** builds on B and J.
6. **E. Skill factory:** builds on all of the above.
