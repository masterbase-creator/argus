# Add Argus to your product

Argus can be the assistant inside your product (an ERP, a CRM, a helpdesk, an accounting app) without you
forking it or copying any of it. Your product stays the source of truth and keeps its own permissions; Argus talks to
it as an MCP server and asks your users before it changes anything. Everything product-specific lives in **your**
repository. This page describes the three hooks that make that work.

| Hook | What it gives you |
|---|---|
| [1. Your product as an MCP server](#1-your-product-as-an-mcp-server) | Argus can read and do what each signed-in person can in your product, and nothing more |
| [2. Offline command hints](#2-offline-command-hints-_metaargusintent) | Your actions work from plain sentences, in your users' languages, with **no AI at all** |
| [3. Update events](#3-staying-current-update-events) | Your deployment moves to each Argus release that passed its tests, automatically |

---

## 1. Your product as an MCP server

Expose an MCP endpoint (streamable HTTP, JSON responses are enough) with `initialize`, `tools/list` and `tools/call`.
Your users add it in Argus under **Connections > Add server**, or in `argus.yaml`:

```yaml
mcp_servers:
  - name: yourapp
    url: https://yourapp.example.com/api/argus/mcp
    headers:
      Authorization: "Bearer <a token your app gave this person>"
```

Recommendations, from products already doing this:

- **One token per person, not per workspace.** Then Argus can only ever do what that person can. Re-read the person,
  their role and their workspace on *every* call, so a permission change applies immediately.
- **Check every level on every call**: is the account and workspace active (platform), is the module licensed for
  the workspace (tenant), does this person's role allow it (user). List only the tools the person may use, and check
  again in `tools/call`.
- **Run your existing code paths** for writes (the same functions your screens call), so audit logs, accounting
  entries and validation stay the same.
- Mark read-only tools with `annotations.readOnlyHint: true`. Argus runs those without asking; anything else goes
  through the user's approval policy and the audit log.
- Return a short human sentence in the result. If the text is JSON with a `message` (and optionally a `link`), Argus
  shows the message as its reply when it handled the request without an AI.

## 2. Offline command hints: `_meta["argus/intent"]`

Argus has a command engine that understands requests **without a model** (`argus/understand`): it matches a request
to a tool by meaning (concepts, not exact words), so word order doesn't matter, small typos are forgiven, and English,
Bangla and Banglish requests match each other. It reads dates ("next friday", "১৫ তারিখ", "3 din pore"), periods
("last quarter", "গত মাস", "ytd", "Q3 2025"), money ("৫০০ টাকা", "$1,500", "দেড় লাখ"), invoice lines
("10 hours design at 50 and logo for 300"), names and emails, and fills your tool's arguments with them. Missing
required arguments are asked for ("Who is it for?").

It works on any MCP tool from its name, title, description and argument names. To make it precise, add hints to the
tool's `_meta`:

```json
{
  "name": "invoice_create",
  "description": "Create a pending sales invoice.",
  "inputSchema": { "type": "object", "required": ["client", "lines"], "properties": { "...": {} } },
  "annotations": { "readOnlyHint": false },
  "_meta": {
    "argus/intent": {
      "examples": ["make an invoice for Acme 10 hours design at 50", "invoice a client",
                   "Acme কে ইনভয়েস করো", "Acme ke invoice koro"],
      "slots": { "client": "name", "lines": "items", "due_date": "date" },
      "defaults": { "currency": "USD" }
    }
  }
}
```

- `examples`: a few ways people ask for it (up to 24). Write them in the languages your users speak.
- `slots`: argument → type. Types: `date`, `period`, `from`, `to`, `money`, `amount`, `currency`, `name`, `email`,
  `items`, `number`, `text`. Without this, types are guessed from argument names (`due_date` → date, `amount` → money,
  `client` → name, `from`/`to` → dates, `lines`/`items` → invoice lines).
- `defaults`: fixed values to send (simple values only).
- Arguments with an `enum` in the schema are filled when the request names a value ("unpaid invoices" → `status:
  "unpaid"`; a period named in the request fills a `period` enum such as `last-month` when it's one of the choices,
  otherwise `from`/`to`).

How Argus uses it (`understand:` in `argus.yaml`):

| Setting | Behaviour |
|---|---|
| `auto` (default) | Requests the engine is sure of run straight away; the rest go to the AI. If the AI can't be reached (offline, no key), the engine answers. |
| `only` | Never call an AI: commands only. The default when no model is chosen. |
| `off` | Always the AI. |

Either way the tool runs through the same approval policy and audit log as an AI's tool call. Requests the AI answered
with a single tool are remembered, so the next time they work offline too (`understand_learn: false` turns that off).
Dates are read day-first (`01/03` is 1 March); set `date_order: mdy` for month-first.

## 3. Staying current: update events

Pin the Argus commit you run (for example in a `ARGUS_VERSION` file your Dockerfile reads) and move the pin when Argus
changes. Two ways to know when to move it; use both if you like.

**Get an event.** When `main` passes the full test suite on every platform, Argus's CI sends a GitHub
`repository_dispatch` event to each repository in its `ARGUS_DOWNSTREAM_REPOS` list:

```json
{ "event_type": "argus-updated", "client_payload": { "sha": "<40-char commit>", "version": "0.5.0" } }
```

To be added, open an issue asking for your repository to be listed and give the Argus maintainers a fine-grained
token for it with *Contents: read and write* (it is stored as the `ARGUS_DOWNSTREAM_TOKEN` secret and used only to send
this event). Or fork Argus and set those two yourself.

**Or poll.** Argus is public, so a scheduled job can read the newest commit on `main` and whether its `tests` run
passed, with no token:

```bash
sha=$(gh api repos/masterbase-creator/argus/commits/main --jq .sha)
gh api "repos/masterbase-creator/argus/actions/runs?head_sha=$sha&event=push" \
  --jq '[.workflow_runs[] | select(.name=="tests")] | first | "\(.status) \(.conclusion)"'   # completed success
```

A receiving workflow in your repository:

```yaml
on:
  repository_dispatch: { types: [argus-updated] }
  schedule: [{ cron: "17 * * * *" }]   # fallback poll
  workflow_dispatch:
jobs:
  bump:
    runs-on: ubuntu-latest
    permissions: { contents: write }
    steps:
      - uses: actions/checkout@v4
      - run: |
          sha="${{ github.event.client_payload.sha }}"
          [ -n "$sha" ] || sha=$(gh api repos/masterbase-creator/argus/commits/main --jq .sha)
          # check it passed (above), run your own integration tests, then:
          echo "$sha" > ARGUS_VERSION
          git commit -am "Argus: update to ${sha:0:12}" && git push
        env: { GH_TOKEN: "${{ github.token }}" }
```

Run your own tests for the integration before committing the new pin; Argus's tests can't know about your product.

---

Argus is AGPL-3.0: if you change Argus itself and offer it to people over a network, the license asks you to
offer them the source of your changed Argus. Check with your own counsel how it applies to your product.
