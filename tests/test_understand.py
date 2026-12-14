"""The offline command engine (argus/understand): requests in English, Bangla and Banglish, with no model."""

import json

import pytest

from argus.understand import values as V
from argus.understand.engine import Engine, intent_from_tool
from argus.understand.text import concepts_of, tokenize

TODAY = "2026-12-14"  # a Monday
PERIODS = ["this-month", "last-month", "this-quarter", "last-quarter", "this-year", "last-year", "all"]
PERIOD_PROPS = {"period": {"type": "string", "enum": PERIODS}, "from": {"type": "string"}, "to": {"type": "string"}}

# An accounting app describing its tools for Argus: examples and argument types in _meta["argus/intent"],
# everything else from the schema.
APP = [
    ("invoice_create", {"properties": {"client": {"type": "string"}, "lines": {"type": "array"}, "due_date": {"type": "string"},
                                       "notes": {"type": "string"}}, "required": ["client", "lines"]},
     {"examples": ["make an invoice for Acme 10 hours design at 50", "make an invoice", "create an invoice", "invoice a client", "bill Beta Ltd 3 chairs at 2500",
                   "Acme কে ইনভয়েস করো", "Acme ke invoice koro"],
      "slots": {"client": "name", "lines": "items", "due_date": "date"}}),
    ("invoice_list", {"properties": {"status": {"type": "string", "enum": ["unpaid", "overdue", "paid", "all"]}, "client": {"type": "string"}}},
     {"examples": ["show unpaid invoices", "list invoices", "who owes us money", "বকেয়া ইনভয়েস দেখাও"], "slots": {"client": "name"}}),
    ("expense_create", {"properties": {"amount": {"type": "number"}, "description": {"type": "string"}, "date": {"type": "string"}},
                        "required": ["amount"]},
     {"examples": ["record an expense of 500 for taxi", "spent 1200 on lunch", "add expense", "খরচ যোগ করো", "khoroch jog koro"],
      "slots": {"amount": "money", "description": "text", "date": "date"}}),
    ("income_summary", {"properties": PERIOD_PROPS},
     {"examples": ["income summary", "how much did we earn", "revenue breakdown", "আয়ের হিসাব দেখাও", "ayer hishab dekhao"]}),
    ("expense_summary", {"properties": PERIOD_PROPS},
     {"examples": ["expense summary", "how much did we spend", "where did the money go", "খরচের হিসাব দেখাও", "khorocher hishab"]}),
    ("profit_loss", {"properties": PERIOD_PROPS},
     {"examples": ["profit and loss", "p&l statement", "are we making a profit", "লাভ ক্ষতি দেখাও", "labh khoti"]}),
    ("growth_statement", {"properties": {**PERIOD_PROPS, "compare": {"type": "string", "enum": ["previous", "last-year"]}}},
     {"examples": ["growth statement", "how are we growing", "revenue growth compared", "প্রবৃদ্ধি দেখাও", "growth dekhao"]}),
    ("balance_sheet", {"properties": {"as_of": {"type": "string"}}}, {"examples": ["balance sheet", "ব্যালেন্স শিট দেখাও"]}),
    ("trial_balance", {"properties": {"as_of": {"type": "string"}}}, {"examples": ["trial balance", "ট্রায়াল ব্যালেন্স"]}),
    ("cash_flow", {"properties": PERIOD_PROPS}, {"examples": ["cash flow statement", "where did cash come from and go", "ক্যাশ ফ্লো দেখাও"]}),
]


@pytest.fixture(scope="module")
def engine():
    return Engine([intent_from_tool(f"mcp__books__{name}", "", "", schema, meta) for name, schema, meta in APP])


def top(engine, text):
    u = engine.understand(text, TODAY)
    return (u.tool.split("__")[-1], u.args) if u else (None, {})


# ------------------------------------------------------------------------------------------------- values
@pytest.mark.parametrize("text,expected", [
    ("due next friday", "2026-12-18"), ("in 2 weeks", "2026-12-28"), ("tomorrow", "2026-12-15"), ("১৫ তারিখ", "2026-12-15"),
    ("3 din pore", "2026-12-17"), ("আগামীকাল", "2026-12-15"), ("1 March 2027", "2027-03-01"), ("2026-03-01", "2026-03-01"),
    ("01/03/2027", "2027-03-01"), ("end of the month", "2026-12-31"), ("monday", "2026-12-21"), ("last friday", "2026-12-11"),
])
def test_dates(text, expected):
    assert [d.value for d in V.read_dates(tokenize(text), TODAY)][:1] == [expected]


@pytest.mark.parametrize("text,start,end,preset", [
    ("last month", "2026-11-01", "2026-11-30", "last-month"), ("this quarter", "2026-10-01", "2026-12-31", "this-quarter"),
    ("last quarter", "2026-07-01", "2026-09-30", "last-quarter"), ("this financial year", "2026-01-01", "2026-12-31", "this-year"),
    ("ytd", "2026-01-01", TODAY, "this-year"), ("Q3 2025", "2025-07-01", "2025-09-30", ""), ("march 2026", "2026-03-01", "2026-03-31", ""),
    ("from 1 march to 31 may", "2026-03-01", "2026-05-31", ""), ("last 30 days", "2026-11-15", TODAY, ""), ("in 2025", "2025-01-01", "2025-12-31", ""),
    ("গত মাসের", "2026-11-01", "2026-11-30", "last-month"), ("এই বছরের", "2026-01-01", "2026-12-31", "this-year"),
    ("goto mash", "2026-11-01", "2026-11-30", "last-month"),
])
def test_periods(text, start, end, preset):
    p = V.read_periods(tokenize(text), TODAY)[0].value
    assert (p.start, p.end, p.preset) == (start, end, preset)


@pytest.mark.parametrize("text,amount,currency", [
    ("৫০০ টাকা", 500, "BDT"), ("$1,500", 1500, "USD"), ("5k taka", 5000, "BDT"), ("দেড় লাখ টাকা", 150000, "BDT"),
    ("two thousand five hundred dollars", 2500, "USD"), ("tk 1,50,000", 150000, "BDT"), ("€12.50", 12.5, "EUR"),
])
def test_money(text, amount, currency):
    assert V.read_money(tokenize(text))[0].value == {"amount": amount, "currency": currency}


def test_line_items():
    lines = V.read_line_items(tokenize("10 hours design at 50 and logo for 300, 3 x chair @ 2,500"), 0, 99)
    assert [(ln["description"], ln["quantity"], ln["rate"]) for ln in lines] == [("design", 10, 50), ("logo", 1, 300), ("chair", 3, 2500)]


def test_typos_and_bangla_suffixes():
    assert "invoice" in concepts_of("invocie")
    assert "expense" in concepts_of("expnses")
    assert "invoice" in concepts_of("ইনভয়েসগুলো")


# ---------------------------------------------------------------------------------------------- requests
@pytest.mark.parametrize("text,tool,args", [
    ("invoice Acme 10 hours design at 50", "invoice_create", {"client": "Acme", "lines": [{"description": "design", "quantity": 10, "rate": 50, "unit": "hours"}]}),
    ("make an invoice for Beta Ltd: logo 300 and 2 banners at 75, due next friday", "invoice_create",
     {"client": "Beta Ltd", "due_date": "2026-12-18"}),
    ("show unpaid invoices", "invoice_list", {"status": "unpaid"}),
    ("overdue invoices for Acme", "invoice_list", {"status": "overdue", "client": "Acme"}),
    ("spent 1200 on lunch yesterday", "expense_create", {"amount": 1200, "date": "2026-12-13"}),
    ("income summary last month", "income_summary", {"period": "last-month", "from": "2026-11-01", "to": "2026-11-30"}),
    ("how much did we earn this year", "income_summary", {"period": "this-year"}),
    ("revenue breakdown from 1 march to 31 may", "income_summary", {"from": "2026-03-01", "to": "2026-05-31"}),
    ("expense summary for Q3", "expense_summary", {"from": "2026-07-01", "to": "2026-09-30"}),
    ("where did our money go last month", "expense_summary", {"period": "last-month"}),
    ("generate the profit and loss for last quarter", "profit_loss", {"period": "last-quarter"}),
    ("growth this year vs last year", "growth_statement", {"period": "this-year", "compare": "last-year"}),
    ("make a growth statement", "growth_statement", {}),
    ("prepare the balance sheet as of 30 june 2026", "balance_sheet", {"as_of": "2026-06-30"}),
    ("trial balance", "trial_balance", {}),
    ("cash flow this quarter", "cash_flow", {"period": "this-quarter"}),
    # Bangla
    ("গত মাসের আয়ের হিসাব দেখাও", "income_summary", {"period": "last-month"}),
    ("এই বছরের খরচের হিসাব দাও", "expense_summary", {"period": "this-year"}),
    ("লাভ ক্ষতি দেখাও", "profit_loss", {}),
    ("ব্যালেন্স শিট দেখাও", "balance_sheet", {}),
    ("বকেয়া ইনভয়েস দেখাও", "invoice_list", {}),
    ("Acme কে ১০ ঘণ্টা ডিজাইন ৫০০ টাকা করে ইনভয়েস করো", "invoice_create", {"client": "Acme"}),
    ("৫০০ টাকা খরচ যোগ করো রিকশা ভাড়া", "expense_create", {"amount": 500}),
    # Banglish
    ("goto mash er ayer hishab dekhao", "income_summary", {"period": "last-month"}),
    ("ei bochorer khoroch er hishab", "expense_summary", {"period": "this-year"}),
    ("Rahim ke 5000 taka invoice koro web design", "invoice_create", {"client": "Rahim"}),
    # typos
    ("incom sumary last month", "income_summary", {"period": "last-month"}),
])
def test_requests(engine, text, tool, args):
    got_tool, got = top(engine, text)
    assert got_tool == tool, (text, engine.rank(text, TODAY)[:3])
    for k, v in args.items():
        if k == "lines":
            assert [{x: ln[x] for x in v[0]} for ln in got[k]][:1] == v
        else:
            assert got.get(k) == v, (text, got)


def test_line_numbers_are_not_reused(engine):
    eng = Engine([intent_from_tool("mcp__x__invoice_create", "", "", {"properties": {"client": {"type": "string"}, "lines": {"type": "array"},
                                                                                     "tax_rate": {"type": "number"}}},
                                   {"examples": ["make an invoice"], "slots": {"client": "name", "lines": "items", "tax_rate": "number"}})])
    u = eng.understand("make an invoice for Acme 10 hours design at 50", TODAY)
    assert u and "tax_rate" not in u.args and u.args["lines"][0]["quantity"] == 10


def test_summary_is_not_a_statement(engine):
    assert top(engine, "income summary last month")[0] == "income_summary"


def test_invoice_lines_and_due_date(engine):
    _, args = top(engine, "make an invoice for Beta Ltd: logo 300 and 2 banners at 75, due next friday")
    assert [(ln["description"], ln["quantity"], ln["rate"]) for ln in args["lines"]] == [("logo", 1, 300), ("banners", 2, 75)]


def test_chat_is_not_a_command(engine):
    for text in ["write a poem about the sea", "what do you think about remote work", "summarise this article for me"]:
        assert engine.understand(text, TODAY) is None, text


def test_missing_argument_is_asked_then_filled(engine):
    u = engine.understand("make an invoice", TODAY)
    assert u and u.tool.endswith("invoice_create") and u.missing == ["client", "lines"]
    u = engine.fill_missing(u, "Acme", TODAY)
    assert u.args["client"] == "Acme" and u.missing == ["lines"]
    u = engine.fill_missing(u, "10 hours design at 50", TODAY)
    assert u.complete and u.args["lines"][0]["rate"] == 50


# ------------------------------------------------------------------------------------------- in the agent
def _fake_app(monkeypatch, calls):
    """Register an accounting app's tools as if an MCP server had been connected."""
    from argus import mcpclient, security, skills
    from argus.understand import _CACHE

    _CACHE.clear()
    reg = {}
    for name, schema, meta in APP:
        argus_name = f"mcp__books__{name}"

        def fn(_n=name, **kw):
            calls.append((_n, kw))
            return json.dumps({"message": f"{_n} done", "link": "/x"})

        fn.__name__ = argus_name
        fn.__argus_mcp__ = ("books", name)
        skills.SKILLS[argus_name] = fn
        security.TOOL_RISK[argus_name] = "net" if not name.endswith("create") else "mcp"
        reg[argus_name] = ("books", name)
    cache = {"books": {"tools": [{"name": n, "title": "", "description": "", "input_schema": s, "intent": m} for n, s, m in APP]}}
    monkeypatch.setattr(mcpclient, "registered", lambda: dict(reg))
    monkeypatch.setattr(mcpclient, "_store", lambda: type("S", (), {"get": lambda self, k, d=None: cache})())
    return reg


def test_agent_runs_a_report_with_no_ai(monkeypatch, isolated):
    from argus.agent import Agent

    calls = []
    _fake_app(monkeypatch, calls)
    a = Agent({**isolated, "model": ""})  # no model at all: offline
    events = list(a.chat("income summary last month"))
    assert calls and calls[0][0] == "income_summary" and calls[0][1]["period"] == "last-month"
    assert any(e["type"] == "text" and "income_summary done" in e["text"] for e in events)


def test_agent_asks_before_writing(monkeypatch, isolated):
    from argus.agent import Agent

    calls, asked = [], []
    _fake_app(monkeypatch, calls)
    a = Agent({**isolated, "model": ""}, approver=lambda tool, args, reason: asked.append(tool) or False)
    list(a.chat("invoice Acme 10 hours design at 50"))
    assert asked == ["mcp__books__invoice_create"] and not calls  # refused: nothing created


def test_agent_follow_up_question(monkeypatch, isolated):
    from argus.agent import Agent

    calls = []
    _fake_app(monkeypatch, calls)
    a = Agent({**isolated, "model": ""}, approver=lambda *a: True)
    first = "".join(e.get("text", "") for e in a.chat("make an invoice"))
    assert "Who" in first or "client" in first.lower()
    list(a.chat("Acme"))
    list(a.chat("10 hours design at 50"))
    assert calls and calls[0][0] == "invoice_create" and calls[0][1]["client"] == "Acme"


def test_agent_falls_back_when_no_ai_is_reachable(monkeypatch, isolated):
    import litellm

    from argus.agent import Agent

    calls = []
    _fake_app(monkeypatch, calls)

    def down(**kw):
        raise litellm.APIConnectionError(message="Connection refused", llm_provider="openai", model="x")

    monkeypatch.setattr(litellm, "completion", down)
    a = Agent({**isolated, "model": "openai/gpt-x", "understand": "auto"})
    # Unsure in auto mode (two tools fit loosely), so the AI is asked first; it is down, so the engine answers.
    list(a.chat("how is the business doing compared with last year"))
    assert calls and calls[0][0] == "growth_statement"


def test_learned_from_the_ai(monkeypatch, isolated):
    from argus import understand

    calls = []
    _fake_app(monkeypatch, calls)
    eng = understand.engine_for(isolated)
    assert eng.understand("what's our money situation", TODAY) is None or eng.understand("what's our money situation", TODAY).tool != "mcp__books__cash_flow"
    understand.learn("what's our money situation", "mcp__books__cash_flow")
    u = understand.engine_for(isolated).understand("what's our money situation", TODAY)
    assert u and u.tool == "mcp__books__cash_flow"
