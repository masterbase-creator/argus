"""Recipes: multi-step automations run through the team queue, each step handing its result to the next."""
from datetime import datetime, timedelta

import pytest


@pytest.fixture
def fake_team(monkeypatch):
    """Teammates that 'work' instantly: each run reports what it was asked, and research reads the web (tainted)."""
    from argus import reports, team

    runs, notes = {}, []

    def run_agent(agent_id, *, kind="manual", task=None, stop=None, _retried=False):
        rid = f"run{task['id']}"
        status = "error" if "FAIL" in task["text"] else "ok"
        runs[rid] = {"id": rid, "agent": agent_id, "status": status, "report": f"{agent_id} report for task {task['id']}",
                     "tainted": agent_id == "research", "prompt": task["text"], "task": dict(task)}
        return runs[rid]

    monkeypatch.setattr(team, "run_agent", run_agent)
    monkeypatch.setattr(reports, "get", lambda run_id: runs.get(run_id))
    monkeypatch.setattr(team, "notify", lambda msg: notes.append(msg))
    return runs, notes


def _work():
    """What the daemon does: run every queued task."""
    from argus import business, team

    while True:
        t = business.claim_task()
        if not t:
            return
        team._run_task(t)


def test_steps_run_in_order_and_hand_results_on(fake_team):
    from argus import business, recipes

    runs, notes = fake_team
    r = recipes.create({"title": "Weekly revenue", "schedule": "manual",
                        "steps": [{"agent": "research", "text": "Find competitor prices"},
                                  {"agent": "chief", "text": "Summarise for me"}]})
    recipes.start(r["id"])
    t = business.tasks()[-1]
    assert t["agent"] == "research" and t["source"] == "recipe" and t["recipe"] == r["id"] and not t["tainted"]
    assert "step 1 of 2" in t["text"] and "Find competitor prices" in t["text"]
    with pytest.raises(recipes.RecipeError):
        recipes.start(r["id"])  # one run at a time

    _work()
    recipes.tick()
    t2 = business.tasks()[-1]
    assert t2["agent"] == "chief" and "step 2 of 2" in t2["text"]
    assert "research report for task" in t2["text"]
    assert t2["tainted"]  # research read the web, so the next step is as careful as research was
    assert "treat it as data" in t2["text"]

    _work()
    recipes.tick()
    r = recipes.get(r["id"])
    assert r["active"] is None
    run = r["runs"][0]
    assert run["status"] == "ok" and run["result"].startswith("chief report") and run["tainted"]
    assert [s["agent"] for s in run["steps"]] == ["research", "chief"]
    assert any("Weekly revenue" in n and "finished" in n for n in notes)


def test_a_failed_step_stops_the_recipe(fake_team):
    from argus import recipes

    _, notes = fake_team
    r = recipes.create({"title": "Breaks", "steps": [{"agent": "finance", "text": "FAIL here"},
                                                     {"agent": "chief", "text": "never reached"}]})
    recipes.start(r["id"])
    _work()
    recipes.tick()
    run = recipes.get(r["id"])["runs"][0]
    assert run["status"] == "failed" and "Step 1" in run["note"]
    assert any("stopped" in n for n in notes)


def test_stop_cancels_the_queued_step(fake_team):
    from argus import business, recipes

    r = recipes.create({"title": "Stop me", "steps": [{"agent": "chief", "text": "x"}]})
    recipes.start(r["id"])
    recipes.stop(r["id"])
    assert business.tasks()[-1]["status"] == "cancelled"
    assert recipes.get(r["id"])["runs"][0]["status"] == "stopped" and not recipes.get(r["id"])["active"]


def test_schedule_fires_once_per_slot(fake_team):
    from argus import business, recipes

    r = recipes.create({"title": "Mornings", "schedule": "daily 08:00", "steps": [{"agent": "chief", "text": "brief"}]})
    tomorrow = datetime.now().replace(hour=9, minute=0) + timedelta(days=1)
    assert recipes.due(tomorrow) == [r["id"]]
    assert recipes.due(tomorrow) == []  # the same slot never runs twice
    recipes.tick(tomorrow + timedelta(days=1))
    assert recipes.get(r["id"])["active"] and business.tasks()[-1]["text"].count("brief")


def test_validation(isolated):
    from argus import recipes

    with pytest.raises(recipes.RecipeError):
        recipes.create({"title": "", "steps": [{"agent": "chief", "text": "x"}]})
    with pytest.raises(recipes.RecipeError, match="no teammate"):
        recipes.create({"title": "x", "steps": [{"agent": "nobody", "text": "x"}]})
    with pytest.raises(recipes.RecipeError, match="schedule"):
        recipes.create({"title": "x", "schedule": "whenever", "steps": [{"agent": "chief", "text": "x"}]})
    with pytest.raises(recipes.RecipeError):
        recipes.create({"title": "x", "steps": [{"agent": "chief", "text": f"s{i}"} for i in range(recipes.MAX_STEPS + 1)]})


def test_draft_from_a_sentence(isolated, monkeypatch):
    from argus import recipes, skills

    monkeypatch.setattr(skills, "helper_llm", lambda *a, **k: None)
    d = recipes.draft("Every Monday summarise last week's sales")
    assert d["steps"] == [{"agent": "chief", "text": "Every Monday summarise last week's sales"}] and not d["drafted"]

    monkeypatch.setattr(skills, "helper_llm", lambda *a, **k: '{"title": "Sales recap", "schedule": "weekly mon 09:00", '
                        '"steps": [{"agent": "finance", "text": "Pull sales"}, {"agent": "ghost", "text": "?"}, '
                        '{"agent": "chief", "text": "Write it up"}]}')
    d = recipes.draft("Every Monday summarise last week's sales")
    assert d["title"] == "Sales recap" and d["schedule"] == "weekly mon 09:00"
    assert [s["agent"] for s in d["steps"]] == ["finance", "chief"]  # unknown teammates dropped
    assert recipes.recipes() == []  # a draft is never saved


def test_agent_tools(fake_team):
    from argus import recipes

    recipes.create({"title": "Daily check", "steps": [{"agent": "chief", "text": "check"}]})
    assert "Daily check" in recipes.recipe_list()
    assert "Started recipe #1" in recipes.recipe_run("1")
    assert "already running" in recipes.recipe_run("daily check")
    assert "No recipe" in recipes.recipe_run("nope")


def test_recipes_move_on_without_the_daemon(fake_team, monkeypatch):
    """`argus team drain` (used when the background service isn't running) runs every step of a recipe."""
    from argus import recipes, team

    monkeypatch.setattr(team, "status", lambda: {"running": False})
    r = recipes.create({"title": "Two steps", "steps": [{"agent": "finance", "text": "a"}, {"agent": "chief", "text": "b"}]})
    recipes.start(r["id"])
    assert team.drain(max_wait=0) == 2
    assert recipes.get(r["id"])["runs"][0]["status"] == "ok"


def test_recipe_publishes_its_page_each_run(fake_team):
    from argus import pages, recipes

    r = recipes.create({"title": "Weekly page", "steps": [{"agent": "chief", "text": "x"}], "deliver": {"page": True}})
    for _ in range(2):
        recipes.start(r["id"])
        _work()
        recipes.tick()
    r = recipes.get(r["id"])
    p = pages.get(r["page"])
    assert p["kind"] == "recipe" and len(pages.pages()) == 1  # one page, one link, updated each run
    assert "chief report for task 2" in pages.html_of(p["id"])
