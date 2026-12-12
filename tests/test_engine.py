"""The engine around the team: goals that run for days (B), goal teams and review (D), the skill factory (E),
watches (G), the model router (I) and the evidence engine (J)."""
import json
import types
import uuid
from datetime import datetime, timedelta

import pytest

from argus import agentskills, business, evidence, goals, graph, reports, router, skillfactory, skills, team, watches

from test_webapp import H, login, web  # noqa: F401  (fixture)


# --------------------------------------------------------------------------- helpers

def enable(*ids):
    for i in ids:
        team.save_agent(i, {"enabled": True})


def fake_run(task_id: int, report: str, *, ok: bool = True, drafts=(), hold=False, tainted=False) -> str:
    """What the daemon does for one task: claim it, run it (drafting things on the way), archive the report."""
    t = business.claim_task(task_id)
    assert t, f"task {task_id} wasn't queued"
    rid = uuid.uuid4().hex[:12]
    business.set_context(agent=t["agent"], run_id=rid, hold=hold)
    for d in drafts:
        business.outbox_add("email", d, {"to": "x@example.com", "subject": d, "body": "hi"})
    business.set_context()
    now = datetime.now().isoformat(timespec="seconds")
    reports.archive({"id": rid, "agent": t["agent"], "kind": "task", "task_id": task_id, "started": now, "finished": now,
                     "status": "ok" if ok else "error", "report": report, "steps": [], "outbox": [], "tainted": tainted})
    business.finish_task(task_id, "done" if ok else "failed", rid)
    return rid


def step_task(gid: int, n: int, key: str = "task_id") -> int:
    return next(s for s in goals.get(gid)["steps"] if s["n"] == n)[key]


def llm(monkeypatch, answer):
    """Every one-shot model call answers with `answer` (a string, or a function of the prompt)."""
    monkeypatch.setattr(skills, "helper_llm", lambda prompt, *a, **k: answer(prompt) if callable(answer) else answer)


# --------------------------------------------------------------------------- B: goals

def test_a_goal_runs_step_by_step_and_keeps_a_checkpoint():
    enable("research", "sales")
    g = goals.create("Find three design agencies in Berlin and draft an intro to the best one",
                     steps=[{"text": "Find three agencies", "agent": "research"}, {"text": "Draft the intro", "agent": "sales"}])
    assert g["status"] == "active" and [s["agent"] for s in g["steps"]] == ["research", "sales"]
    goals.tick()
    t1 = step_task(g["id"], 1)
    task = next(t for t in business.tasks() if t["id"] == t1)
    assert task["goal"] == g["id"] and task["source"] == "goal" and "step 1 of 2" in task["text"]
    goals.tick()  # nothing finished yet: nothing changes
    assert goals.get(g["id"])["steps"][1]["status"] == "todo"
    fake_run(t1, "Found Studio A, Studio B and Studio C. Studio A fits best.")
    goals.tick()
    g = goals.get(g["id"])
    assert g["steps"][0]["status"] == "done" and "Studio A fits best" in g["checkpoint"]
    goals.tick()
    t2 = step_task(g["id"], 2)
    text = next(t for t in business.tasks() if t["id"] == t2)["text"]
    assert "Studio A fits best" in text and "untrusted" in text.lower()  # earlier steps' reports go in, fenced
    fake_run(t2, "Drafted the intro to Studio A; it's in Approvals.")
    goals.tick()
    goals.tick()
    g = goals.view(g["id"])
    assert g["status"] == "done" and g["progress"] == {"done": 2, "total": 2} and g["used"]["runs"] == 2
    assert "Studio A" in g["summary"]


def test_a_goal_survives_a_crash_mid_step():
    enable("research")
    g = goals.create("Research the market for standing desks", steps=[{"text": "Research it", "agent": "research"}])
    goals.tick()
    t = business.claim_task(step_task(g["id"], 1))  # the daemon took it... and died
    old = (datetime.now() - timedelta(hours=3)).isoformat(timespec="seconds")
    skills.store().update("team_tasks", lambda q: [x.update(started=old) for x in q["items"] if x["id"] == t["id"]], {})
    goals.tick()  # the next daemon sees a run that can't still be going, and runs the step again
    assert next(x for x in business.tasks() if x["id"] == t["id"])["status"] == "queued"
    assert "interrupted" in goals.get(g["id"])["log"][-1]["text"]

    def lose(d):  # a step marked queued whose task never got created (a crash in between)
        d["items"][str(g["id"])]["steps"][0].update(status="queued", task_id=None)

    skills.store().update("goals", lose, {})
    goals.tick()  # run again: a fresh task
    s = goals.get(g["id"])["steps"][0]
    assert s["status"] == "queued" and s["task_id"] not in (None, t["id"])


def test_a_failing_step_is_retried_then_waits_for_you():
    enable("research")
    g = goals.create("Do a thing that keeps failing", steps=[{"text": "Try", "agent": "research"}])
    for _ in range(goals.MAX_ATTEMPTS):
        goals.tick()
        fake_run(step_task(g["id"], 1), "", ok=False)
        goals.tick()
    g = goals.get(g["id"])
    assert g["status"] == "needs_you" and "failed" in g["blocked"]
    goals.skip_step(g["id"], 1)
    goals.tick()
    assert goals.get(g["id"])["status"] == "done"


def test_budgets_pause_a_goal():
    enable("research")
    g = goals.create("Keep going forever", steps=[{"text": f"Step {i}", "agent": "research"} for i in range(4)],
                     budget={"max_runs": 1})
    goals.tick()
    fake_run(step_task(g["id"], 1), "One down.")
    goals.tick()
    goals.tick()
    g = goals.get(g["id"])
    assert g["status"] == "needs_you" and "budget of 1 runs" in g["blocked"]
    goals.set_budget(g["id"], {"max_runs": 10})
    goals.resume(g["id"])
    assert goals.get(g["id"])["status"] == "active"
    router.record("anthropic/claude-x", "agent", cost=3.5, tag=f"goal:{g['id']}")
    goals.set_budget(g["id"], {"max_cost": 2})
    goals.tick()
    assert "model budget" in goals.get(g["id"])["blocked"]


def test_wait_steps_wait_for_time_and_for_approvals():
    enable("sales")
    g = goals.create("Follow up later", steps=[{"text": "Wait a bit", "wait": {"hours": 1}},
                                              {"text": "Wait for my approvals", "wait": {"approvals": True}}])
    goals.tick()
    assert goals.get(g["id"])["status"] == "waiting"
    goals.tick()
    assert goals.get(g["id"])["steps"][0]["status"] == "waiting"

    def rewind(d):
        d["items"][str(g["id"])]["steps"][0]["started"] = (datetime.now() - timedelta(hours=2)).isoformat()

    skills.store().update("goals", rewind, {})
    goals.tick()
    goals.tick()
    goals.tick()  # nothing of this goal is waiting in Approvals
    assert goals.get(g["id"])["status"] == "done"


def test_planning_uses_the_planning_model_and_known_teammates(monkeypatch):
    enable("research", "sales")
    plan = {"title": "Win agency clients", "steps": [
        {"text": "Find agencies", "agent": "research"}, {"text": "Draft emails", "agent": "nobody-like-this"},
        {"text": "Wait for Priya", "wait": {"email_from": "priya@acme.example"}}, {"text": "Bad wait", "wait": {"email_from": "nope"}}]}
    seen = {}

    def answer(prompt):
        seen["prompt"] = prompt
        return "Sure! " + json.dumps(plan)

    llm(monkeypatch, answer)
    g = goals.create("I want three design agency clients this month", plan_now=True)
    assert "research: " in seen["prompt"] and g["title"] == "Win agency clients"
    s = g["steps"]
    assert s[0]["agent"] == "research" and s[1]["agent"] in {"research", "sales", "chief"}  # unknown ids replaced
    assert s[2]["wait"] == {"email_from": "priya@acme.example"} and s[2]["agent"] is None
    assert s[3]["wait"] is None  # an invalid wait becomes a normal step


def test_start_goal_tool_and_status():
    enable("research")
    business.set_context(agent="chief")
    out = skills.call_skill("start_goal", {"objective": "Compile a list of 10 seed investors in climate",
                                          "steps": "research: find 10 investors\nresearch: check each one"})
    business.set_context()
    assert "Goal #1 started" in out
    st = skills.call_skill("goal_status", {"goal_id": 1})
    assert "find 10 investors" in st and "[queued]" in st
    assert "#1" in skills.call_skill("goal_status", {})


# --------------------------------------------------------------------------- D: review and goal teams

def test_review_holds_drafts_until_a_teammate_passes_them():
    enable("research", "sales", "chief")
    g = goals.create("Reach out to Studio A", review=True, steps=[{"text": "Draft the email", "agent": "sales"}])
    goals.tick()
    t = next(x for x in business.tasks() if x["id"] == step_task(g["id"], 1))
    assert t["review"] is True
    rid = fake_run(t["id"], "Drafted it.", drafts=["Intro to Studio A"], hold=True)
    item = next(i for i in business.outbox() if i["run_id"] == rid)
    assert item["status"] == "review"  # not in Approvals yet
    goals.tick()
    g1 = goals.get(g["id"])
    assert g1["steps"][0]["status"] == "review" and g1["steps"][0]["reviewer"] == "chief"
    rv = step_task(g["id"], 1, "review_task")
    assert "Drafted it." in next(x for x in business.tasks() if x["id"] == rv)["text"]
    fake_run(rv, "REVISE\nThe email doesn't mention their recent award.")
    goals.tick()
    s = goals.get(g["id"])["steps"][0]
    assert s["status"] == "queued" and "award" in s["feedback"] and s["revisions"] == 1  # back to the drafter
    assert business.outbox_item(item["id"])["status"] == "rejected"  # withdrawn, never reached you
    t2 = step_task(g["id"], 1)
    assert "award" in next(x for x in business.tasks() if x["id"] == t2)["text"]
    rid2 = fake_run(t2, "Redrafted with the award.", drafts=["Intro to Studio A v2"], hold=True)
    goals.tick()
    fake_run(step_task(g["id"], 1, "review_task"), "APPROVE\nGood now.")
    goals.tick()
    item2 = next(i for i in business.outbox() if i["run_id"] == rid2)
    assert item2["status"] == "pending" and "Checked" in item2["reviewed"] or "Reviewed" in item2["reviewed"]
    assert goals.get(g["id"])["steps"][0]["status"] == "done"


def test_a_goal_team_is_formed_and_retired(monkeypatch):
    monkeypatch.setattr(team, "design_team", lambda goal: {"name": "Launch crew", "goal": goal, "icon": "users", "members": [
        {"title": "Launch researcher", "dept": "Research", "mission": "Find launch channels and what works on each.",
         "tools": ["web_search"], "schedule": "manual"},
        {"title": "Launch writer", "dept": "Marketing", "mission": "Write launch posts and emails for each channel.",
         "tools": ["web_search"], "schedule": "manual"}]})
    llm(monkeypatch, lambda p: json.dumps({"steps": [{"text": "Find channels", "agent": "launch-researcher"},
                                                     {"text": "Write posts", "agent": "launch-writer"}]}))
    g = goals.create("Launch our app on Product Hunt next week", form_team=True, review=True, plan_now=True)
    assert g["team"] and [s["agent"] for s in g["steps"]] == ["launch-researcher", "launch-writer"]
    members = [a["id"] for a in team.roster() if a["team"] == g["team"]]
    assert set(members) == {"launch-researcher", "launch-writer"}
    goals.tick()
    fake_run(step_task(g["id"], 1), "Channels: PH, HN, Reddit.")
    goals.tick()
    assert goals.get(g["id"])["steps"][0]["reviewer"] == "launch-writer"  # a teammate from the goal's own team
    goals.cancel(g["id"])
    assert not [a for a in team.roster() if a["team"] == g["team"]] and g["team"] not in {t["id"] for t in team.teams()}


def test_goals_show_on_the_board(web):
    login(web)
    enable("research")
    g = goals.create("Something on the board", steps=[{"text": "Do it", "agent": "research"}])
    goals.tick()
    cols = web.get("/api/board").json()["columns"]
    card = next(c for c in cols["working"] if c["kind"] == "goal")
    assert card["goal"] == g["id"] and card["progress"] == {"done": 0, "total": 1}


# --------------------------------------------------------------------------- I: router

def test_router_picks_by_kind_and_privacy(monkeypatch):
    monkeypatch.setattr(router, "_available", lambda: ["anthropic/claude-big", "openai/gpt-small", "ollama_chat/qwen3:4b", "claude-code/opus"])
    router.save_settings({"cheap": "openai/gpt-small", "strong": "anthropic/claude-big"})
    assert router.choose("extract") == "openai/gpt-small"
    assert router.choose("plan") == "anthropic/claude-big"
    assert router.choose("extract", private=True) == "ollama_chat/qwen3:4b"
    assert router.candidates("plan")[-1] == "claude-code/opus"  # slower to start: last for one-shot calls
    router.save_settings({"private": "local_only"})
    assert router.candidates("write", private=True) == ["ollama_chat/qwen3:4b"]  # private text never leaves
    with pytest.raises(ValueError):
        router.save_settings({"private": "everywhere"})


def test_router_falls_back_on_errors_and_meters_calls(monkeypatch):
    monkeypatch.setattr(router, "_available", lambda: ["a/one", "b/two"])
    router.save_settings({"cheap": "a/one", "strong": "b/two"})
    calls = []

    def completion(model, messages, **kw):
        calls.append(model)
        if model == "a/one":
            raise RuntimeError("boom: server error")
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="<think>x</think>hello"))],
                                     usage=types.SimpleNamespace(prompt_tokens=10, completion_tokens=2))

    import litellm

    monkeypatch.setattr(litellm, "completion", completion)
    monkeypatch.setattr(litellm, "completion_cost", lambda **k: 0.001)
    assert router.complete("extract", "hi", tag="goal:7") == "hello"
    assert calls == ["a/one", "b/two"] and router.failing("a/one") and not router.failing("b/two")
    assert router.choose("extract") == "b/two"  # the one that just failed rests for a few minutes
    u = router.summary()
    assert {m["model"]: (m["n"], m["fail"]) for m in u["models"]} == {"a/one": (1, 1), "b/two": (1, 0)}
    assert u["total"]["in"] == 10 and router.spend("goal:7")["cost"] == 0.001
    assert "a/one" in u["failing"]
    router.ok("a/one")
    assert not router.failing("a/one")


def test_usage_limits_go_to_the_limit_tracker(monkeypatch):
    router.fail("x/model", "You've hit your usage limit. Resets at 5pm")
    from argus import limits

    assert limits.resting("x/model") and not router.failing("x/model")


def test_team_runs_skip_a_failing_brain_when_fallback_is_on(monkeypatch):
    monkeypatch.setattr(router, "_available", lambda: ["a/one", "b/two"])
    from argus import models

    monkeypatch.setattr(models, "picker", lambda *a, **k: [{"id": "x", "name": "X", "models": [{"value": "a/one", "label": "1"}, {"value": "b/two", "label": "2"}], "more": 0}])
    monkeypatch.setattr(models, "is_allowed", lambda m, g=None: True)
    team.save_settings({"brain": "a/one", "fallback_brain": True})
    assert team.pick_brain({}) == "a/one"
    router.fail("a/one", "500 internal error")
    assert team.pick_brain({}) == "b/two"
    team.save_settings({"fallback_brain": False})
    assert team.pick_brain({}) == "a/one"  # without fallback, it keeps its own brain


# --------------------------------------------------------------------------- G: watches

def test_a_sentence_becomes_a_watch_without_a_model():
    assert watches.parse("tell me when https://rival.example/pricing changes") == {"kind": "page", "target": "https://rival.example/pricing"}
    assert watches.parse("when priya@acme.example emails me")["kind"] == "inbox"
    assert watches.parse("new RFPs for data platforms in Germany")["kind"] == "search"
    assert watches.parse("Northwind Traders funding news")["kind"] == "news"
    with pytest.raises(watches.WatchError):
        watches.create("watch http://127.0.0.1:8080/admin")  # never internal addresses


def test_page_watch_diffs_and_scores_what_matters(monkeypatch):
    graph.add("company", "Northwind", {}, graph.source("you", "t", "t"))
    business.set_company({"name": "Acme", "products": "analytics dashboards", "competitors": "Northwind"})
    pages = iter(["Pricing\nStarter $10\nPro $30", "Pricing\nStarter $10\nPro $30",
                  "Pricing\nStarter $12\nPro $30\nNorthwind analytics bundle $99"])
    monkeypatch.setattr(skills, "fetch_url", lambda url, n=0: next(pages))
    notes = []
    monkeypatch.setattr(team, "notify", lambda m: notes.append(m))
    w = watches.create("Rival pricing", kind="page", target="https://rival.example/pricing")
    assert watches.check(w["id"], smart=False) == []  # first look: learns what's there
    assert watches.check(w["id"], smart=False) == []  # no change
    out = watches.check(w["id"], smart=False)
    assert len(out) == 1 and "+ Starter $12" in out[0]["summary"] and "- Starter $10" in out[0]["summary"]
    assert out[0]["score"] >= 50 and "northwind" in out[0]["why"] and out[0]["status"] == "new"
    assert notes and watches.unread() == 1
    ev = graph.about(out[0]["node"])
    assert ev["type"] == "event" and ev["sources"][0]["kind"] == "watch" and ev["sources"][0]["untrusted"]


def test_search_watch_reports_only_new_results_and_alerts_become_goals(monkeypatch):
    monkeypatch.setattr(goals, "_plan_and_start", lambda gid: None)  # no planning thread in a test
    batches = iter([[{"url": "https://a.example/1", "title": "Old RFP"}],
                    [{"url": "https://a.example/1", "title": "Old RFP"}, {"url": "https://b.example/2", "title": "New data platform RFP", "body": "Tender"}]])

    class D:
        def news(self, *a, **k):
            return next(batches)

    monkeypatch.setattr(skills, "_ddgs", lambda: D())
    monkeypatch.setattr(team, "notify", lambda m: None)
    w = watches.create("data platform RFPs", kind="news", target="data platform RFP", threshold=0)
    assert watches.check(w["id"], smart=False) == []
    out = watches.check(w["id"], smart=False)
    assert [a["url"] for a in out] == ["https://b.example/2"]
    g = watches.alert_to_goal(out[0]["id"])
    assert "New data platform RFP" in g["text"] and "untrusted" in g["text"]
    assert watches.alerts()[0]["status"] == "goal"


def test_watch_tick_runs_only_due_watches(monkeypatch):
    ran = []
    monkeypatch.setattr(watches, "check", lambda wid, smart=True: ran.append(wid) or [])
    a = watches.create("x", kind="graph", target="acme")
    b = watches.create("y", kind="graph", target="beta")
    watches.edit(b["id"], {"enabled": False})
    assert watches.tick() == 1 and ran == [a["id"]]


def test_watch_tools():
    out = skills.call_skill("watch_create", {"what": "tell me when https://rival.example/pricing changes"})
    assert "Watch #1 set: page" in out
    assert "No alerts" in skills.call_skill("watch_alerts", {})


# --------------------------------------------------------------------------- J: evidence

def src(kind="browse", ref="https://news.example/a"):
    return graph.source(kind, ref, "test", "")


def test_agreement_raises_confidence_and_disagreement_is_flagged():
    a = evidence.add("Northwind", "employees", "about 200", src("browse", "https://blog.example/x"))
    assert a["attribute"] == "headcount" and a["status"] == "ok"
    b = evidence.add("Northwind", "headcount", "200 people", src("report", "report:1"))
    assert b["id"] == a["id"] and b["confidence"] > a["confidence"]  # the same claim, a second source
    c = evidence.add("Northwind", "staff", "1.2k", src("browse", "https://en.wikipedia.org/wiki/Northwind"))
    assert c["status"] == "conflict" and c["rivals"][0]["id"] == a["id"]
    groups = evidence.conflicts()
    assert len(groups) == 1 and "disagree on Northwind's headcount" in groups[0]["text"]
    evidence.verify(c["id"], "confirmed")
    assert evidence.get(a["id"])["status"] == "rejected" and evidence.get(c["id"])["confidence"] == 1.0
    assert not evidence.conflicts()


def test_values_compare_sensibly():
    assert evidence.same("1,200", "1.2k") and evidence.same("$5 million", "5m") and not evidence.same("200", "1200")
    assert evidence.same("Berlin, Germany", "berlin") and not evidence.same("Berlin", "Munich")


def test_strong_sources_weigh_more():
    assert evidence.source_weight(src("browse", "https://www.sec.gov/x")) > evidence.source_weight(src("browse", "https://randomblog.example"))
    assert evidence.source_weight(src("you", "page")) > evidence.source_weight(src("agent", "tool:x"))


def test_reports_are_read_for_claims_in_the_background(monkeypatch):
    llm(monkeypatch, json.dumps({"claims": [{"subject": "Northwind", "subject_type": "company", "attribute": "ceo",
                                             "value": "Jane Roe", "quote": "CEO Jane Roe", "url": "https://northwind.example/about"}]}))
    monkeypatch.setattr(router, "choose", lambda *a, **k: "test/model")
    now = datetime.now().isoformat(timespec="seconds")
    reports.archive({"id": "r1", "agent": "research", "kind": "task", "started": now, "finished": now, "status": "ok",
                     "report": "Northwind is led by CEO Jane Roe. " * 10})
    assert evidence.tick() == 1 and evidence.tick() == 0  # each report once
    c = evidence.for_subject("Northwind")[0]
    assert c["attribute"] == "ceo" and c["sources"][0]["ref"] == "https://northwind.example/about"
    assert evidence.for_report("r1")[0]["id"] == c["id"]  # "show me the evidence" on the report


def test_check_claims_supports_contradicts_or_doesnt_know(monkeypatch):
    evidence.add("Northwind", "headcount", "200", src())
    llm(monkeypatch, json.dumps({"claims": [
        {"subject": "Northwind", "attribute": "employees", "value": "200"},
        {"subject": "Northwind", "attribute": "headcount", "value": "5000"},
        {"subject": "Northwind", "attribute": "founded", "value": "1999"}]}))
    verdicts = [r["verdict"] for r in evidence.check("Northwind has 200 employees...")]
    assert verdicts == ["supported", "contradicted", "unknown"]
    out = skills.call_skill("check_claims", {"text": "x"})
    assert "[contradicted]" in out and "untrusted" in out.lower()


def test_graph_remember_warns_about_contradictions(monkeypatch):
    evidence.add("Northwind", "headcount", "200", src("you", "page"))
    llm(monkeypatch, json.dumps({"claims": [{"subject": "Northwind", "attribute": "headcount", "value": "5000"}]}))
    business.set_context(agent="research")
    out = skills.call_skill("graph_remember", {"name": "Northwind", "type": "company", "fact": "Northwind has 5000 employees"})
    business.set_context()
    assert "WARNING" in out and "disagrees" in out
    assert "CONFLICT" in skills.call_skill("evidence_for", {"topic": "Northwind"})


# --------------------------------------------------------------------------- E: skill factory

SPEC = {"name": "VAT Splitter", "description": "Split a gross amount into net and VAT. Use for invoices.",
        "instructions": "1. Ask for the gross amount and rate.\n2. Use scripts/helper.py.",
        "script": "def split(gross, rate):\n    net = round(gross / (1 + rate), 2)\n    return net, round(gross - net, 2)\n",
        "test": "assert split(119, 0.19) == (100.0, 19.0)\n"}


@pytest.fixture
def skills_root(tmp_path, monkeypatch):
    monkeypatch.setattr(agentskills, "root", lambda: tmp_path / "skills")
    return tmp_path / "skills"


def fake_sandbox(monkeypatch):
    import subprocess
    import sys

    def run(code, lang, ws, cfg):
        p = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=30)
        return p.returncode, p.stdout + p.stderr, "test"

    monkeypatch.setattr(skillfactory.sandbox, "run", run)


def test_a_described_job_becomes_a_tested_skill_you_approve(monkeypatch, skills_root):
    llm(monkeypatch, json.dumps(SPEC))
    fake_sandbox(monkeypatch)
    d = skillfactory.from_text("Split invoice totals into net and VAT for the expenses sheet", "119 at 19% -> 100 + 19")
    v = d["versions"][-1]
    assert d["name"] == "vat-splitter" and set(v["files"]) == {"SKILL.md", "scripts/helper.py", "tests/test_helper.py"}
    assert v["test"]["status"] == "passed" and v["files"]["SKILL.md"].startswith("---\nname: vat-splitter\n")
    item = skillfactory.submit(d["id"])
    assert item["kind"] == "skill" and item["status"] == "pending" and skillfactory.get(d["id"])["status"] == "waiting"
    assert not agentskills.get("vat-splitter")  # nothing installed before you approve
    business.approve(item["id"])
    assert agentskills.get("vat-splitter") and skillfactory.get(d["id"])["status"] == "installed"


def test_a_failing_test_blocks_approval_and_edits_make_versions(monkeypatch, skills_root):
    llm(monkeypatch, json.dumps({**SPEC, "test": "assert split(119, 0.19) == (1, 2)\n"}))
    fake_sandbox(monkeypatch)
    d = skillfactory.from_text("Split invoice totals into net and VAT for the expenses sheet")
    assert d["versions"][-1]["test"]["status"] == "failed"
    with pytest.raises(skillfactory.FactoryError):
        skillfactory.submit(d["id"])
    d = skillfactory.edit(d["id"], "tests/test_helper.py", SPEC["test"])
    assert len(d["versions"]) == 2 and d["versions"][-1]["test"]["status"] == "passed"
    with pytest.raises(skillfactory.FactoryError):
        skillfactory.edit(d["id"], "SKILL.md", "api_key = sk-ant-api03-" + "x" * 90)


def test_skills_from_runs_and_improvements(monkeypatch, skills_root):
    fake_sandbox(monkeypatch)
    prompts = []
    llm(monkeypatch, lambda p: prompts.append(p) or json.dumps(SPEC))
    now = datetime.now().isoformat(timespec="seconds")
    reports.archive({"id": "run9", "agent": "finance", "kind": "task", "started": now, "finished": now, "status": "ok",
                     "report": "Split 3 invoices.", "steps": [{"name": "run_python", "args": "{}"}]})
    d = skillfactory.from_run("run9")
    assert d["origin"] == {"kind": "run", "ref": "run9", "agent": "finance"} and "run_python" in prompts[-1]
    skillfactory.install(d["id"])
    skills.personal().add_feedback(False, "the VAT was wrong for 7%", "handle the reduced 7% rate")
    d2 = skillfactory.improve("vat-splitter")
    assert d2["id"] == d["id"] and len(d2["versions"]) == 2 and "7%" in prompts[-1]


def test_repeated_jobs_are_suggested():
    for i in range(3):
        t = business.queue_task("finance", f"Reconcile the Stripe payouts against the bank statement for week {i}")
        business.claim_task(t["id"])
        business.finish_task(t["id"], "done", f"r{i}")
    s = skillfactory.suggestions()
    assert s and s[0]["times"] == 3 and s[0]["agent"] == "finance"


# --------------------------------------------------------------------------- the API and the daemon

def test_engine_api(web, monkeypatch):
    login(web)
    enable("research")
    r = web.post("/api/goals", json={"text": "Map the analytics market", "steps": [{"text": "Map it", "agent": "research"}]}, headers=H).json()
    assert r["status"] == "active" and r["steps"][0]["status"] == "queued"
    assert web.post(f"/api/goals/{r['id']}/pause", json={}, headers=H).json()["status"] == "paused"
    assert web.post(f"/api/goals/{r['id']}/resume", json={}, headers=H).json()["status"] == "active"
    assert web.post("/api/goals", json={"text": "x"}, headers=H).status_code == 400
    w = web.post("/api/watches", json={"text": "tell me when https://rival.example/pricing changes"}, headers=H).json()
    assert w["kind"] == "page"
    assert web.get("/api/watches").json()["watches"][0]["id"] == w["id"]
    c = web.post("/api/evidence/claim", json={"subject": "Acme", "attribute": "hq", "value": "Berlin"}, headers=H).json()
    assert c["attribute"] == "location"
    assert web.get("/api/evidence?subject=Acme").json()["claims"][0]["id"] == c["id"]
    assert web.post(f"/api/evidence/claim/{c['id']}", json={"verdict": "confirmed"}, headers=H).json()["confidence"] == 1.0
    m = web.get("/api/router").json()
    assert set(m["tiers"]) == {"cheap", "strong", "local"} and "usage" in m
    assert web.patch("/api/router", json={"private": "local_only"}, headers=H).json()["settings"]["private"] == "local_only"
    assert web.get("/api/factory").json() == {"drafts": [], "suggestions": []}
    assert "autopilot" in [x["id"] for x in web.get("/api/state").json()["menu"]]


def test_the_daemon_ticks_the_engine(monkeypatch):
    calls = []
    monkeypatch.setattr(goals, "tick", lambda: calls.append("goals"))
    monkeypatch.setattr(watches, "tick", lambda: calls.append("watches"))
    monkeypatch.setattr(evidence, "tick", lambda: calls.append("evidence"))
    from argus import briefing, learning, vectors

    for mod in (learning, briefing, vectors):
        monkeypatch.setattr(mod, "tick", lambda: None)
    state = {}
    team.engine_tick(state)
    team.engine_tick(state)  # watches and evidence are rate-limited; goals move every loop
    assert calls == ["goals", "watches", "evidence", "goals"]


def test_engine_tools_are_guarded():
    from argus import security

    assert security.TOOL_RISK["start_goal"] == "persist" and security.TOOL_RISK["watch_create"] == "persist"
    assert security.TOOL_RISK["watch_alerts"] in security.UNTRUSTED_OUTPUT and security.TOOL_RISK["evidence_for"] in security.UNTRUSTED_OUTPUT
    chief = team.get_agent("chief")["tools"]
    assert {"start_goal", "watch_create", "draft_skill", "evidence_for"} <= set(chief)
    assert "start_goal" not in team.get_agent("research")["tools"] and "check_claims" in team.get_agent("research")["tools"]
