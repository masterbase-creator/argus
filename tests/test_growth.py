"""Usage limits, the team's permanent memory, teammate chats, custom teams, and finding/converting clients
(Reddit, Hacker News, X, Facebook/Instagram, lead scoring, payment links)."""

import json
import time
from datetime import datetime, timedelta

import httpx
import pytest

from argus import auth, business, connectors, limits, reports, security, skills, social, team


@pytest.fixture(autouse=True)
def owner_context():
    from argus.webapp import server

    saved = dict(server.STATE)
    business.set_context()
    social._tokens.clear()
    yield
    business.set_context()
    server.STATE.clear()
    server.STATE.update(saved)


def brains(monkeypatch, *names):
    from argus import models

    group = {"id": "test", "name": "Test", "kind": "api", "models": [{"value": n, "label": n, "note": ""} for n in names], "more": 0}
    monkeypatch.setattr(models, "picker", lambda *a, **k: [group])


def script(monkeypatch, *runs):
    """Fake brain: each call to chat() plays the next list of events. Records what it was asked."""
    calls, queue = [], list(runs)

    def chat(self, prompt, attachments=None):
        calls.append({"prompt": prompt, "session": self.claude_session, "messages": list(self.messages)})
        self.claude_session = f"sess-{len(calls)}"
        for ev in queue.pop(0):
            yield ev

    monkeypatch.setattr(team.TeamAgent, "chat", chat)
    return calls


@pytest.fixture
def http(monkeypatch):
    calls, routes = [], []

    def fake(method, url, headers, **kw):
        calls.append({"method": method, "url": url, "headers": headers, **kw})
        for m, prefix, resp in routes:
            if m == method and url.startswith(prefix):
                status, body = resp(kw) if callable(resp) else resp
                if isinstance(body, (bytes, str)):
                    return httpx.Response(status, content=body if isinstance(body, bytes) else body.encode(), request=httpx.Request(method, url))
                return httpx.Response(status, json=body, request=httpx.Request(method, url))
        return httpx.Response(404, json={"message": "Not Found"}, request=httpx.Request(method, url))

    monkeypatch.setattr(connectors, "_http", fake)
    monkeypatch.setattr(social, "_http", fake)
    monkeypatch.setattr(social.time, "sleep", lambda s: None)
    fake.calls, fake.routes = calls, routes
    return fake


def _set_not_before_past():
    def upd(q):
        for t in q.get("items", []):
            if t.get("not_before"):
                t["not_before"] = "2000-01-01T00:00:00"

    skills.store().update("team_tasks", upd, {})


# ============================================================================ usage limits

@pytest.mark.parametrize("text, expect", [
    ("Claude AI usage limit reached|{epoch}", "epoch"),
    ("You've hit your usage limit. Try again in 2 hours 30 minutes.", timedelta(hours=2, minutes=30)),
    ("Rate limit exceeded. retry-after: 40s", timedelta(seconds=40)),
    ('{"error": {"type": "usage_limit_reached", "resets_in_seconds": 3600}}', timedelta(hours=1)),
])
def test_reset_time_is_read_from_the_message(text, expect):
    now = datetime(2026, 10, 16, 10, 0, 0)
    epoch = int((now + timedelta(hours=3)).timestamp())
    got = limits.parse_reset(text.replace("{epoch}", str(epoch)), now)
    assert got == (datetime.fromtimestamp(epoch) if expect == "epoch" else now + expect)


def test_clock_style_reset_times():
    now = datetime(2026, 10, 16, 16, 20)
    assert limits.parse_reset("5-hour limit reached ∙ resets 3pm", now) == datetime(2026, 10, 17, 15, 0)  # already past: tomorrow
    assert limits.parse_reset("limit reached, resets at 17:30", now) == datetime(2026, 10, 16, 17, 30)
    assert limits.parse_reset("Weekly limit reached · resets Oct 20, 9am", now) == datetime(2026, 10, 20, 9, 0)
    assert limits.parse_reset("usage limit reached", now) is None


def test_a_report_about_rate_limits_is_not_a_limit():
    assert limits.is_notice("You've hit your limit · resets 3pm (Asia/Dhaka)")
    assert limits.is_notice("Claude AI usage limit reached|1760620000")
    long_report = "## API review\n" + "Our rate limit is 100/min and the usage limit reached by customers is fine. " * 10
    assert not limits.is_notice(long_report)


def test_limit_mid_run_pauses_saves_progress_and_resumes_the_same_session(monkeypatch):
    brains(monkeypatch, "claude-code")
    calls = script(monkeypatch,
                   [{"type": "tool_call", "name": "web_search", "args": "{}"}, {"type": "text", "text": "Three findings so far."},
                    {"type": "error", "text": f"Claude AI usage limit reached|{int(time.time()) + 7200}"}],
                   [{"type": "text", "text": "Final brief: all done."}])
    business.queue_task("research", "Write the market brief", source="owner", thread=True)
    r = team._run_task(business.claim_task())
    assert r["status"] == "limited" and "Paused" in r["report"]
    assert limits.resting("claude-code") and limits.resting("claude-code/opus")  # one window per account
    t = business.tasks()[0]
    assert t["status"] == "queued" and t["not_before"] > datetime.now().isoformat()
    assert t["resume"]["steps"] == ["web_search"] and t["resume"]["claude_session"] == "sess-1"
    assert "Three findings" in t["resume"]["notes"]
    assert business.claim_task() is None  # nothing runs before the reset
    assert reports.thread("research")[-1]["status"] == "limited"

    limits.clear()
    _set_not_before_past()
    r2 = team._run_task(business.claim_task())
    assert r2["status"] == "ok" and calls[1]["session"] == "sess-1" and "continue" in calls[1]["prompt"]
    assert business.tasks()[0]["status"] == "done"
    assert not limits.status()


def test_limit_notice_as_the_answer_is_caught(monkeypatch):
    brains(monkeypatch, "claude-code")
    script(monkeypatch, [{"type": "text", "text": "You've hit your limit · resets 3pm (Asia/Dhaka)"}])
    r = team.run_agent("research", kind="scheduled")
    assert r["status"] == "limited"
    until = datetime.fromisoformat(limits.resting("claude-code")["until"])
    assert (until.hour, until.minute) == (15, 0)


def test_scheduled_run_hit_by_a_limit_is_not_lost(monkeypatch):
    brains(monkeypatch, "claude-code")
    script(monkeypatch, [{"type": "error", "text": "usage limit reached, try again in 1 hours"}])
    r = team._run_scheduled("research")
    assert r["status"] == "limited"
    t = business.tasks()[-1]
    assert t["source"] == "schedule" and t["agent"] == "research" and t.get("not_before")
    assert "scheduled" in team._prompt(team.get_agent("research"), "task", {**t, "resume": None})


def test_resting_brain_waits_or_hands_over_to_another(monkeypatch):
    brains(monkeypatch, "claude-code", "ollama_chat/qwen3")
    limits.hit("claude-code", "usage limit reached, try again in 2 hours")
    calls = script(monkeypatch, [{"type": "text", "text": "done locally"}])
    r = team.run_agent("research")
    assert r["status"] == "limited" and calls == []  # nothing started
    team.save_settings({"fallback_brain": True})
    assert team.pick_brain(team.get_agent("research")) == "ollama_chat/qwen3"
    assert team.run_agent("research")["status"] == "ok"


def test_drain_returns_instead_of_spinning_when_limited(monkeypatch):
    brains(monkeypatch, "claude-code")
    limits.hit("claude-code", "usage limit reached, try again in 3 hours")
    business.queue_task("research", "brief", source="owner")
    assert team.drain(max_wait=0) == 1
    t = business.tasks()[0]
    assert t["status"] == "queued" and t["not_before"] and business.next_waiting_task()


# ============================================================================ the team's permanent memory

def _run(i, agent="research", report=None, day=None):
    started = (day or datetime(2026, 9, 1) + timedelta(hours=i)).isoformat(timespec="seconds")
    return {"id": f"run{i:05d}", "agent": agent, "kind": "scheduled", "started": started, "finished": started,
            "status": "ok", "steps": [], "report": report or f"Routine report number {i}.", "outbox": [], "tainted": True}


def test_reports_are_kept_forever_and_searchable():
    team._save_run(_run(0, report="Lisbon hotel market report. Saved: [/api/files/Lisbon_Report.pdf](/api/files/Lisbon_Report.pdf)"))
    for i in range(1, 420):
        team._save_run(_run(i))
    assert len(skills.store().get("team_runs")) == 300  # the quick list stays small
    found = reports.search("lisbon")
    assert [r["id"] for r in found] == ["run00000"] and found[0]["files"] == ["Lisbon_Report.pdf"]
    out = skills.call_skill("find_report", {"query": "lisbon hotel"})
    assert "run00000" in out and "/api/files/Lisbon_Report.pdf" in out and "<untrusted_content" in out
    assert "Lisbon hotel market report" in reports.read_report("run00000")
    assert reports.search("2026-09-01", limit=50) and all(r["started"].startswith("2026-09-01") for r in reports.search("2026-09-01"))
    p1 = reports.page(limit=50)
    p2 = reports.page(before=p1["next"], limit=50)
    assert len(p1["items"]) == 50 and p2["items"][0]["started"] < p1["items"][-1]["started"]
    assert not set(r["id"] for r in p1["items"]) & set(r["id"] for r in p2["items"])


def test_find_files_searches_names_and_text(isolated, tmp_path):
    from argus import documents

    isolated["output_dir"] = str(tmp_path / "out")
    skills.configure(isolated)
    documents.make_pdf("Market report", "# Prep\n\nLisbon pricing questions", "Prep_Note")
    assert "Prep_Note.pdf" in reports.find_files("lisbon pricing")
    assert reports.find_files("nothing-like-this") == "No matching files."


# ============================================================================ teammate chats

def test_thread_messages_become_tasks_with_conversation_context(monkeypatch):
    brains(monkeypatch, "claude-code")
    reports.post("research", "owner", "Find me 3 cities for our next hotel")
    reports.post("research", "agent", "Here are three: Porto, Lisbon, Faro.", tainted=True)
    t = business.queue_task("research", "Which one is cheapest?", source="owner", thread=True)
    prompt = team._prompt(team.get_agent("research"), "task", t)
    assert "Porto" in prompt and "Which one is cheapest?" in prompt and "<untrusted_content" in prompt
    calls = script(monkeypatch, [{"type": "text", "text": "Lisbon is cheapest."}])
    team._run_task(business.claim_task())
    last = reports.thread("research")[-1]
    assert last["role"] == "agent" and "cheapest" in last["text"] and calls
    assert reports.unread()["research"] == 2
    reports.mark_read("research")
    assert "research" not in reports.unread()


def test_thread_ids_cannot_escape_the_store():
    with pytest.raises(ValueError):
        reports.thread("../secrets")


# ============================================================================ your own teammates and teams

def test_custom_teammate_gets_safe_tools_only():
    a = team.create_agent({"title": "LinkedIn Prospector", "mission": "Find clinic managers on LinkedIn and qualify them.",
                           "tools": ["web_search", "run_shell", "remember", "crm_add_lead", "nope"], "schedule": "daily 09:00"})
    assert a["id"] == "linkedin-prospector" and a["custom"] and set(a["tools"]) == {"web_search", "crm_add_lead"}
    assert team.create_agent({"title": "LinkedIn Prospector", "mission": "Another one with the same name, fine."})["id"] == "linkedin-prospector-2"
    with pytest.raises(ValueError):
        team.create_agent({"title": "X", "mission": "short"})
    with pytest.raises(ValueError):
        team.delete_agent("chief")
    business.set_context(agent="chief")
    assert "Delegated" in business.delegate("linkedin-prospector", "Find 5 clinic managers")


def test_team_from_a_template_shares_its_goal(monkeypatch):
    t = team.create_team(**{k: team.TEMPLATES["clients"][k] for k in ("name", "goal")}, members=team.TEMPLATES["clients"]["members"])
    members = [a for a in team.roster() if a["team"] == t["id"]]
    assert len(members) == 4 and all(a["custom"] for a in members)
    assert "reddit_watch" in members[0]["tools"]
    system = team.TeamAgent({**skills._cfg(), "model": "test/model"}, members[0]).system()
    assert team.TEMPLATES["clients"]["goal"][:40] in system
    team.delete_team(t["id"])
    assert not [a for a in team.roster() if a["team"] == t["id"]] and len(team.teams()) == 1


def test_designed_team_is_sanitised(monkeypatch):
    brains(monkeypatch, "claude-code")
    design = {"name": "Clinic growth", "goal": "Book demos", "members": [
        {"title": "Scout", "icon": "rocket", "schedule": "every 1m", "mission": "Find clinics", "routine": "Search",
         "tools": ["reddit_watch", "run_shell", "update_profile"]}]}
    monkeypatch.setattr(team.Agent, "ask", lambda self, p: "Here you go:\n" + json.dumps(design))
    out = team.design_team("Find clinics that need booking software and book demos")
    m = out["members"][0]
    assert m["tools"] == ["reddit_watch"] and m["schedule"] == "manual" and m["icon"] == "sparkles"


# ============================================================================ Reddit (no account needed to find posts)

def _listing(*posts):
    return {"data": {"children": [{"kind": "t3", "data": {"id": p[0], "subreddit": "smallbusiness", "author": p[3] if len(p) > 3 else "someone",
                                                         "title": p[1], "selftext": p[2], "permalink": f"/r/smallbusiness/comments/{p[0]}/x/",
                                                         "created_utc": time.time() - 3600, "score": 3, "num_comments": 1}} for p in posts]}}


def test_watch_list_finds_new_posts_ranked_by_intent_without_an_account(http):
    business.set_company({"name": "Acme", "watch_keywords": "booking software\nappointment app"})
    http.routes.append(("GET", "https://www.reddit.com/search.json", (200, _listing(
        ("a1", "Looking for booking software for my clinic? Budget $50/month", "Any recommendations?"),
        ("a2", "I built a booking app", "Show and tell"),
        ("a3", "Me again", "my own post", "argus_owner")))))
    connectors.save_private("reddit", {"username": "argus_owner"})
    out = social.reddit_watch()
    assert out.index("[a1]") < out.index("[a2]") and "[a3]" not in out
    assert all("oauth" not in c["url"] for c in http.calls)  # public pages, no token
    assert "0 new post" in social.reddit_watch()  # remembered what it saw
    assert security.TOOL_RISK["reddit_watch"] == "net"


def test_reddit_falls_back_to_rss_when_json_is_refused(http):
    atom = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Need a CRM for my agency?</title>'
            '<author><name>/u/jane</name></author><link href="https://www.reddit.com/r/agency/comments/zz9/need_a_crm/"/>'
            '<updated>' + datetime.now().astimezone().isoformat() + '</updated><content>&lt;p&gt;Any suggestions?&lt;/p&gt;</content></entry></feed>')
    http.routes.append(("GET", "https://www.reddit.com/search.json", (429, {"message": "Too Many Requests"})))
    http.routes.append(("GET", "https://www.reddit.com/search.rss", (200, atom)))
    posts = social.search_posts("crm", [], days=7)
    assert posts[0]["id"] == "zz9" and posts[0]["author"] == "jane" and "suggestions" in posts[0]["selftext"]



def test_reddit_without_an_account_says_so_and_falls_back_to_web_search(http, monkeypatch):
    from argus import skills

    http.routes.append(("GET", "https://www.reddit.com/search.json", (403, {"message": "Blocked"})))
    http.routes.append(("GET", "https://www.reddit.com/search.rss", (404, "<feed/>")))
    monkeypatch.setattr(skills, "web_search", lambda q, max_results=6, timelimit="": (
        "[1] Need a clinic CRM? https://www.reddit.com/r/medicine/comments/ab1/x/ people asking\n[2] Vendor page https://vendor.example"))
    out = social.reddit_search("clinic crm", days=7)
    assert "Connect a free Reddit app" in out and "reddit.com/r/medicine" in out and "vendor.example" not in out

def _reddit_connected(http):
    connectors.save("reddit", {"client_id": "abc123XYZ", "client_secret": "s3cr3t-app-secret", "daily_replies": "3"})
    connectors.save_private("reddit", {"refresh_token": "rt-123456789", "username": "argus_owner"})
    http.routes.append(("POST", "https://www.reddit.com/api/v1/access_token", (200, {"access_token": "at-xyz-987654321", "expires_in": 3600})))
    http.routes.append(("POST", "https://oauth.reddit.com/api/comment", (200, {"json": {"errors": [], "data": {"things": [{"data": {"permalink": "/r/smallbusiness/comments/a1/x/c9/"}}]}}})))


def test_reddit_reply_limits_hold_even_with_full_authority(http):
    assert "isn't connected" in social.reddit_draft_reply("https://www.reddit.com/r/smallbusiness/comments/a1/x/", "Here is a long helpful answer.")
    _reddit_connected(http)
    team.save_settings({"authority": "full"})
    business.set_context(agent="scout", tainted=True, run_id="r1")
    url = "https://www.reddit.com/r/smallbusiness/comments/a1/x/"
    out = social.reddit_draft_reply(url, "Happy to help: for a small clinic, start with the free tier of any tool and check reminders.")
    assert out.startswith("Done") and "Replied on Reddit" in out
    post = next(c for c in http.calls if c["url"].endswith("/api/comment"))
    assert post["data"]["thing_id"] == "t3_a1" and post["headers"]["Authorization"] == "bearer at-xyz-987654321"
    assert "already replied" in social.reddit_draft_reply(url, "Another helpful answer, a second time around.")
    linked = social.reddit_draft_reply("https://www.reddit.com/r/smallbusiness/comments/b2/y/", "Have a look at https://acme.example for this.")
    assert "Drafted" in linked and business.outbox()[-1]["status"] == "pending"  # a link always waits for you
    assert "one link" in social.reddit_draft_reply("https://www.reddit.com/r/other/comments/c3/z/", "See https://a.example and https://b.example now")
    assert "2 replies in r/smallbusiness" in social.reddit_draft_reply("https://www.reddit.com/r/smallbusiness/comments/d4/w/", "A third reply in the same sub today.")


def test_reddit_sign_in_needs_a_state_this_server_issued(http):
    _reddit_connected(http)
    with pytest.raises(business.BusinessError):
        social.reddit_finish("code", "forged-state", "http://127.0.0.1:7860/api/oauth/reddit/callback")
    url = social.reddit_auth_url("http://127.0.0.1:7860/api/oauth/reddit/callback")
    state = url.split("state=")[1].split("&")[0]
    http.routes.insert(0, ("POST", "https://www.reddit.com/api/v1/access_token", (200, {"access_token": "at-new-123456", "refresh_token": "rt-new-123456"})))
    http.routes.append(("GET", "https://oauth.reddit.com/api/v1/me", (200, {"name": "argus_owner"})))
    assert social.reddit_finish("code", state, "http://127.0.0.1:7860/api/oauth/reddit/callback") == "argus_owner"
    with pytest.raises(business.BusinessError):  # single use
        social.reddit_finish("code", state, "http://127.0.0.1:7860/api/oauth/reddit/callback")
    assert "rt-new-123456" not in json.dumps(connectors.public())


def test_hacker_news_search(http):
    http.routes.append(("GET", "https://hn.algolia.com/api/v1/search_by_date", (200, {"hits": [
        {"objectID": "42", "author": "pg", "created_at": "2026-10-15T10:00:00Z", "title": "Ask HN: Looking for a bookkeeping tool?", "story_text": "Any recommendations?"}]})))
    out = social.hn_search("bookkeeping")
    assert "news.ycombinator.com/item?id=42" in out and "intent≈" in out


# ============================================================================ X

def test_oauth1_signature_matches_the_reference_example():
    keys = {"api_key": "xvz1evFS4wEEPTGEFPHBog", "api_secret": "kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Z7kBw",
            "access_token": "370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb", "access_secret": "LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE"}
    hdr = social.oauth1_header("POST", "https://api.twitter.com/1.1/statuses/update.json",
                               {"status": "Hello Ladies + Gentlemen, a signed OAuth request!", "include_entities": "true"}, keys,
                               nonce="kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg", ts="1318622958")
    assert 'oauth_signature="hCtSmYh%2BiHYCEqBWrE7C7hYmtUk%3D"' in hdr


def _x_connected(http):
    connectors.save("x", {"api_key": "consumerKEY123", "api_secret": "consumer-secret-abc", "access_token": "123-token-abc",
                          "access_secret": "token-secret-abc"})
    skills.store().put("x_me", {"id": "99", "username": "acme"})
    http.routes.append(("POST", "https://api.x.com/2/tweets", (201, {"data": {"id": "555"}})))


def test_x_replies_to_strangers_and_cold_dms_wait_for_you(http):
    _x_connected(http)
    team.save_settings({"authority": "full"})
    business.set_context(agent="social", tainted=True, run_id="r2")
    skills.store().put("x_engaged", ["777"])
    assert "Posted on X" in social.x_draft_post("Thanks for the shout-out!", reply_to="https://x.com/jane/status/777")
    out = social.x_draft_post("Have you tried Acme?", reply_to="8880001112")
    assert "the owner decides" in out and business.outbox()[-1]["status"] == "pending"
    assert "too long" in social.x_draft_post("x" * 281)
    assert "unsolicited" in social.x_draft_dm("12345", "Hi there")
    sent = [c for c in http.calls if c["url"].endswith("/2/tweets")]
    assert len(sent) == 1 and sent[0]["json"]["reply"]["in_reply_to_tweet_id"] == "777"
    assert sent[0]["headers"]["Authorization"].startswith("OAuth ") and "token-secret-abc" not in sent[0]["headers"]["Authorization"]


# ============================================================================ Facebook & Instagram

def test_messenger_replies_only_inside_the_24_hour_window(http):
    connectors.save("meta", {"page_token": "EAAG" + "x" * 60, "page_id": "1001"})
    business.set_context(agent="social")
    old = (datetime.now().astimezone() - timedelta(hours=1)).isoformat()
    fresh = (datetime.now().astimezone() + timedelta(hours=5)).isoformat()
    skills.store().put("meta_windows", {"2001": old, "2002": fresh})
    assert "24 hours" in social.meta_draft("message", "Thanks for asking!", target_id="2001")
    assert "Drafted" in social.meta_draft("message", "Thanks for asking!", target_id="2002")
    assert "Instagram account" in social.meta_draft("ig_post", "New post", image_url="https://cdn.example/a.jpg")
    connectors.save_private("meta", {"ig_id": "3001"})
    assert "image_url" in social.meta_draft("ig_post", "New post", image_url="")
    http.routes.append(("POST", "https://graph.facebook.com/v23.0/1001/messages", (200, {"message_id": "m1"})))
    item = business.approve(business.outbox()[-1]["id"])
    assert item["status"] == "done" and "Messenger reply sent" in item["result"]
    sent = next(c for c in http.calls if c["url"].endswith("/messages"))
    assert json.loads(sent["data"]["recipient"]) == {"id": "2002"}


# ============================================================================ qualifying and converting leads

def test_qualification_scores_and_alerts_on_hot_leads(monkeypatch):
    seen = []
    monkeypatch.setattr(team, "notify", lambda m: seen.append(m))
    business.set_context(agent="scout", tainted=True)
    lead, _ = business.add_lead({"name": "Jane", "platform": "reddit", "handle": "u/jane_clinic", "source": "https://reddit.com/x"})
    dup, created = business.add_lead({"name": "Someone else", "platform": "reddit", "handle": "jane_clinic"})
    assert not created and dup["id"] == lead["id"]  # same person on the same platform
    assert "fit and intent are required" in business.crm_qualify(lead["id"], fit=-1, intent=50)
    out = business.crm_qualify(lead["id"], fit=90, intent=95, budget=70, authority=80, need=90, timing=80, summary="Asked for a tool")
    assert "now qualified" in out
    x = next(x for x in business.leads() if x["id"] == lead["id"])
    assert x["status"] == "qualified" and x["score"] >= 80 and x["qualification"]["fit"] == 90
    assert any("Hot lead" in m for m in seen)
    business.draft_post("X", "unrelated")
    business.outbox_add("reddit", "Reply", {"text": "Helpful answer", "lead_id": lead["id"]})
    hist = business.crm_history(lead["id"])
    assert "Helpful answer" in hist and "unrelated" not in hist and "Qualified" in hist


def test_payment_links_always_wait_and_follow_up_after_approval(http):
    connectors.save("stripe", {"key": "rk_test_" + "a" * 24})
    team.save_settings({"authority": "full"})
    business.set_context(agent="sales", tainted=True)
    lead, _ = business.add_lead({"name": "Jane", "email": "jane@clinic.example"})
    out = social.stripe_payment_link(490, "eur", "Website audit", lead_id=lead["id"])
    item = business.outbox()[-1]
    assert "approves payment links personally" in out and item["status"] == "pending" and not item.get("auto")
    http.routes.append(("POST", "https://api.stripe.com/v1/prices", (200, {"id": "price_1"})))
    http.routes.append(("POST", "https://api.stripe.com/v1/payment_links", (200, {"url": "https://buy.stripe.com/test_abc"})))
    done = business.approve(item["id"], {"amount": "450"})
    assert done["result"] == "Payment link: https://buy.stripe.com/test_abc"
    price = next(c for c in http.calls if c["url"].endswith("/v1/prices"))
    assert price["data"]["unit_amount"] == 45000 and price["data"]["currency"] == "eur"
    follow = business.tasks()[-1]
    assert follow["agent"] == "sales" and "buy.stripe.com/test_abc" in follow["text"]


# ============================================================================ web endpoints

def _client():
    from fastapi.testclient import TestClient

    from argus.webapp import server

    server.STATE.update(hosts={"testserver"}, origins={"http://testserver"}, base="http://testserver")
    server.LOGIN_FAILS.clear()
    c = TestClient(server.app, follow_redirects=False)
    pw = skills.store().secret("web_password")
    assert c.post("/api/login", json={"password": pw}, headers={"X-Argus": "1", "Origin": "http://testserver"}).status_code == 200
    return c


H = {"X-Argus": "1", "Origin": "http://testserver"}


def test_thread_and_activity_endpoints(monkeypatch):
    monkeypatch.setattr(team, "kick", lambda: None)
    c = _client()
    r = c.post("/api/team/agents/research/thread", json={"text": "Find the Lisbon report"}, headers=H)
    assert r.status_code == 200 and business.tasks()[-1]["thread"] is True
    assert c.post("/api/team/agents/research/thread", json={"text": "x"}).status_code == 403  # no origin header
    th = c.get("/api/team/agents/research/thread").json()
    assert th["messages"][-1]["text"] == "Find the Lisbon report" and th["tasks"][0]["status"] == "queued"
    for i in range(45):
        team._save_run(_run(i))
    page = c.get("/api/team/runs?limit=30").json()
    assert len(page["items"]) == 30 and page["next"]
    older = c.get("/api/team/runs?limit=30&before=" + page["next"]).json()
    assert len(older["items"]) == 15
    assert c.get("/api/team/runs?q=number 7.").json()["items"][0]["id"] == "run00007"
    mates = c.get("/api/team/mates").json()
    assert any(m["id"] == "scout" for m in mates)
    assert c.get("/api/team/agents/..%2Fsecrets/thread").status_code == 404


def test_oauth_callback_is_reachable_but_needs_state():
    from fastapi.testclient import TestClient

    from argus.webapp import server

    server.STATE.update(hosts={"testserver"}, origins={"http://testserver"}, base="http://testserver")
    anon = TestClient(server.app, follow_redirects=False)
    r = anon.get("/api/oauth/reddit/callback?code=x&state=forged")
    assert r.status_code == 200 and "error=" in r.text  # public page, but nothing was connected
    assert not connectors.conf("reddit").get("refresh_token")
    assert anon.get("/api/oauth/reddit/start").status_code == 401  # starting needs a session
