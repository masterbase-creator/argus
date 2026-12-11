# What people use Argus for

Argus is one assistant plus an AI team, and you shape it to your work. This page shows how 18 kinds of people set it
up. Each one lists what Argus does for them, how to set it up, and prompts to try.

**Three building blocks show up everywhere:**

- **Purpose chats.** Under **Customize menu**, add a chat with a name, an icon and standing instructions ("You are my
  thesis supervisor…"). Every chat you start from it follows them, so you get your own specialist assistants.
- **Teammates.** 16 ready-made roles work on a schedule and report back. Turn on the ones you need, turn off the rest,
  or design your own team. Everything they want to send waits in **Approvals**; the **Board** shows all their work.
- **Your knowledge.** Drag documents into the **You** drawer (or `argus learn ~/Notes`) and Argus answers from them.
  Everything is encrypted on your computer.

**Choosing a brain for private work:** with a cloud model (Claude, ChatGPT, Gemini…), what you send goes to that
provider. For confidential material (client files, patient or legal documents, unpublished research), use a **local
model** in Ollama: nothing leaves your computer. You can switch brains per chat.

**Contents:** [Student](#student) · [Solo worker / freelancer](#solo-worker--freelancer) ·
[Entrepreneur](#entrepreneur) · [Solo developer](#solo-developer) · [Solopreneur](#solopreneur) ·
[Business owner](#business-owner) · [Employee](#employee) · [Accountant](#accountant) · [Lawyer](#lawyer) ·
[Researcher](#researcher) · [Online trader](#online-trader-crypto-forex) · [Stock trader](#stock-trader) ·
[Content creator](#content-creator) · [Online seller](#online-seller-e-commerce) · [Consultant](#consultant) ·
[Teacher](#teacher) · [Job seeker](#job-seeker) · [Real estate agent](#real-estate-agent)

---

## Student

**What Argus does for you:** explains anything at your level, turns lecture notes into study material, researches
with real sources and keeps your deadlines in one place.

**Set it up**
- Brain: a free local model works well for studying; a frontier model for hard subjects.
- Persona: **Teacher**.
- Drop your lecture slides, readings and notes into the **You** drawer.
- Purpose chats: "Exam coach" (quizzes you, explains mistakes) and "Essay feedback" (comments, never rewrites).
- Teammate: **Personal Assistant** for a morning note with your reminders.

**Try**
- *"From my Biology week 4 notes, make 20 flashcards and a one-page summary as a PDF."*
- *"Quiz me on thermodynamics, one question at a time, harder each time I'm right."*
- *"DeepSearch: what do recent studies say about sleep and memory? Cite papers."*
- *"Plot this data and explain the trend"* (runs Python safely in the sandbox).

> Use it to learn, not to hand in its work: check your school's rules on AI.

---

## Solo worker / freelancer

**What Argus does for you:** keeps your inbox, clients, proposals and invoices under control so you can do the work
you're paid for.

**Set it up**
- Connect email (IMAP/SMTP) and your calendar.
- Teammates: **Inbox Manager** (triage and draft replies), **Finance Controller** (weekly snapshot, overdue reminders),
  **Operations & Admin** (deadlines and renewals).
- Fill in **Company profile** so drafts sound like you.

**Try**
- *"Draft a proposal for a 3-week website redesign for a bakery, as a Word document."*
- *"Which clients haven't paid yet? Draft a polite reminder for each."*
- *"Plan my week: these four projects, their deadlines and my calls."*

Every email and invoice reminder waits in **Approvals** until you click send.

---

## Entrepreneur

**What Argus does for you:** validates ideas, studies the market and competitors, and runs early marketing and sales
while you build.

**Set it up**
- Teammates: **Research Analyst** (daily market scan), **Lead Hunter** and **Closer** (pipeline), **Marketing Lead**,
  **Chief of Staff** (morning brief across all of it).
- Turn on **Leads** in Customize menu to see the CRM.

**Try**
- *"DeepSearch: who are the top 10 competitors for an AI bookkeeping app for freelancers? Pricing, positioning, gaps.
  Make a comparison spreadsheet."*
- *"Write a one-page pitch and a 10-slide deck outline as PowerPoint."*
- *"Find 20 potential early customers that match my ideal customer, with sources."*

---

## Solo developer

**What Argus does for you:** an engineering team around you: issues fixed as pull requests, dependencies and
security advisories watched, your sites monitored.

**Set it up**
- Connect GitHub with a fine-grained token limited to the repos you choose.
- Teammates: **Software Engineer** (fixes issues, opens PRs you approve), **Tech Lead** (advisories, releases,
  triage), **DevOps Engineer** (uptime, latency, TLS expiry), **Production Engineer** (runbooks, postmortems).
- Use Argus inside Claude Code through MCP, or point your tools at its OpenAI-compatible API.

**Try**
- *"Fix issue #42 in my-app and open a pull request."* The code is changed in a throwaway copy, tested in the sandbox,
  and pushed to a new branch only after you approve.
- *"Any security advisories this week for FastAPI, React or Postgres?"*
- *"Watch https://myapp.com and tell me if it's down or the certificate expires soon."*

---

## Solopreneur

**What Argus does for you:** a one-person business with a team behind it: content, community, sales and support
running on schedules, with you approving what goes out.

**Set it up**
- Teammates: **Community Scout** (finds people on Reddit, Hacker News and X asking for what you sell, drafts helpful
  replies), **Social Media Manager**, **Marketing Lead**, **Customer Support** (answers from your knowledge base),
  **Closer** (follow-ups and Stripe payment links).
- Put your FAQ, pricing and product docs in the knowledge base.
- Team settings > "How much may your agents do alone?": start with **Ask me**.

**Try**
- *"Find people this week asking for a tool like mine and draft replies that help first, without a sales pitch."*
- *"Plan next month's content calendar: 3 posts a week, one newsletter."*
- *"Send this customer a payment link for the annual plan"* (always waits for your approval).

---

## Business owner

**What Argus does for you:** a morning brief across the whole business, an inbox that sorts itself, and an eye on
money, deadlines and customers.

**Set it up**
- Teammates: **Chief of Staff** (daily brief and decisions for you), **Inbox Manager**, **Finance Controller**,
  **Operations & Admin**, **Customer Support**.
- Connect email, calendar, Stripe and Slack. Use the **Board** to see everything in progress.
- Turn on **24/7 mode** so the team keeps working while your laptop is closed (macOS and Linux).

**Try**
- *"What needs my decision today?"*
- *"Summarise last month: revenue, top customers, overdue invoices, and three things to fix."*
- *"Which supplier contracts renew in the next 60 days?"*

---

## Employee

**What Argus does for you:** a private assistant for your own work: meeting prep, reports, writing, spreadsheets and
research. It runs on your computer, not on your employer's systems.

**Set it up**
- Purpose chats: "Meeting prep", "Write like me" (paste a few of your emails as examples), "Excel helper".
- Persona: **Regular** or **Researcher**.

**Try**
- *"Turn these notes into a status update for my manager, five bullet points."*
- *"Analyse this sales spreadsheet: trends by region, and make a chart."*
- *"Prepare me for tomorrow's meeting with the logistics team: agenda and likely questions."*

> Follow your company's policy on AI tools and on what data may leave work systems. With a **local model**, nothing
> leaves your computer.

---

## Accountant

**What Argus does for you:** reads invoices, statements and spreadsheets, reconciles and summarises them, drafts
client emails and keeps deadlines.

**Set it up**
- Brain: a **local model** for client data, or a cloud model only for non-confidential work.
- Purpose chats: "Reconciliation" and "Client emails".
- Teammates: **Operations & Admin** (filing deadlines), **Inbox Manager** (sorts client documents).

**Try**
- *"Compare these two CSV exports and list transactions that don't match."* (pandas in the sandbox)
- *"Read these 30 invoice PDFs and make an Excel sheet: supplier, date, amount, VAT."*
- *"Draft an email asking this client for their missing Q3 receipts."*

> Argus helps you work faster; check its numbers before you rely on them.

---

## Lawyer

**What Argus does for you:** summarises long documents, compares contract versions, drafts first versions and finds
sources, with your files kept on your computer.

**Set it up**
- Brain: a **local model** for anything privileged or confidential.
- Put templates and your own clause library in the knowledge base.
- Purpose chats: "Contract review" (lists risks and unusual clauses), "Plain-English summary".

**Try**
- *"Summarise this 60-page agreement: parties, term, termination, liability caps, anything unusual."*
- *"Compare version 2 and version 3 of this contract and list every change."*
- *"Draft a first version of a mutual NDA from my template, for a software vendor."*

> Argus isn't a lawyer and can be wrong. Verify every citation and conclusion before you rely on it.

---

## Researcher

**What Argus does for you:** literature search with citations, reading and comparing papers, data analysis in a
sandbox and drafts in your field's style.

**Set it up**
- Persona: **Researcher**. Use **DeepSearch** for anything that needs sources.
- Add your papers, notes and datasets to the knowledge base.
- Teammate: **Research Analyst**, re-aimed at your field, for a daily scan of new work.

**Try**
- *"DeepSearch: state of the art in protein structure prediction since 2024, with citations."*
- *"From my notes, list the open questions in chapter 3 and papers that address them."*
- *"Run a t-test on this CSV and plot the distributions."*

---

## Online trader (crypto, forex)

**What Argus does for you:** research and discipline: market news and sentiment summaries, a trading journal, and
analysis of your own trade history.

**Set it up**
- Purpose chats: "Trading journal" (asks what you planned, what happened, what you'll change) and "Morning market
  brief".
- Teammate: **Personal Assistant** with your watchlist as interests.

**Try**
- *"Summarise this week's news and sentiment on Bitcoin and Ethereum, with sources."*
- *"Analyse my trade history CSV: win rate, average win and loss, worst drawdown, and patterns by time of day."*
- *"Here's my plan for this trade. Play devil's advocate."*

> Argus doesn't trade for you, connect to an exchange or give financial advice. Decisions and risk are yours.

---

## Stock trader

**What Argus does for you:** company research from filings and news, earnings summaries, watchlist briefs and
analysis of your own portfolio data.

**Set it up**
- Purpose chats: "Earnings summary" and "Investment journal".
- Teammate: **Research Analyst**, re-aimed at your watchlist.

**Try**
- *"Summarise the latest earnings call for this company: guidance, margins, risks management mentioned."*
- *"DeepSearch: what changed for these five companies this week? Sources only from reputable outlets."*
- *"Analyse my portfolio export: sector exposure, concentration, and returns vs the index."*

> Argus doesn't place orders or give investment advice. Check numbers against the original filings.

---

## Content creator

**What Argus does for you:** ideas from trends, scripts and posts in your voice, a posting rhythm and replies to your
community.

**Set it up**
- Teammates: **Marketing Lead** (trends, content calendar), **Social Media Manager** (mentions, comments, messages).
- Purpose chat: "My voice" with a few of your best posts as examples.

**Try**
- *"Ten video ideas from what's trending in personal finance this week."*
- *"Turn this video transcript into a newsletter, a thread and three short posts."*

---

## Online seller (e-commerce)

**What Argus does for you:** product descriptions, customer emails, competitor pricing checks and order or review
summaries.

**Set it up**
- Teammates: **Customer Support** (answers from your FAQ and policies), **Marketing Lead**, **Finance Controller**.

**Try**
- *"Write product descriptions for these 12 items in my brand's tone."*
- *"What do my 1-star reviews have in common? Suggest fixes."*
- *"Compare prices for this product on five competitor sites."*

---

## Consultant

**What Argus does for you:** client research, proposals, workshop materials and reports, with a clean pipeline.

**Set it up**
- Teammates: **Lead Hunter** and **Closer**, **Research Analyst**.
- Purpose chat: "Client report" with your report structure.

**Try**
- *"Research this company before Monday's call: business model, recent news, likely challenges."*
- *"Turn my workshop notes into a 15-slide PowerPoint with recommendations."*

---

## Teacher

**What Argus does for you:** lesson plans, worksheets, quizzes and feedback, adapted to your students' level.

**Set it up**
- Persona: **Teacher**. Put your curriculum in the knowledge base.

**Try**
- *"A 45-minute lesson plan on photosynthesis for 12-year-olds, with a worksheet as PDF."*
- *"Write three versions of this quiz at different difficulty levels."*

---

## Job seeker

**What Argus does for you:** finds roles, tailors your CV and cover letters, and prepares you for interviews.

**Set it up**
- Put your CV in the knowledge base. Purpose chat: "Interview coach".

**Try**
- *"Tailor my CV to this job ad and write a cover letter, both as Word documents."*
- *"Mock interview for a product manager role: one question at a time, then feedback."*

---

## Real estate agent

**What Argus does for you:** listing descriptions, market research, lead follow-ups and viewing schedules.

**Set it up**
- Teammates: **Lead Hunter**, **Closer** (follow-ups, meetings), **Inbox Manager**.

**Try**
- *"Write a listing for a 3-bedroom flat with these details, warm but factual."*
- *"Summarise recent sales and price trends in this neighbourhood, with sources."*
- *"Follow up with everyone who viewed the Elm Street house this week."*

---

**Not on the list?** Argus adapts: describe your work to it ("I run a small yoga studio, design me a team") and it
proposes teammates for you to review before anything is created.
