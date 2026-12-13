"""Shared team mode: invites, roles enforced by the server, private chats, and the owner's personal side kept private."""
import pytest
from fastapi.testclient import TestClient

from tests.test_webapp import H, login, web  # noqa: F401

PW = "a-long-member-password"


def _join(web, role="member", can_approve=False, name="Priya"):  # noqa: F811
    """The owner invites someone; they accept in a fresh browser. Returns that person's client."""
    login(web)
    r = web.post("/api/people/invite", json={"role": role, "can_approve": can_approve}, headers=H).json()
    token = r["url"].split("t=")[1]
    other = TestClient(web.server.app, follow_redirects=False)
    assert other.get(f"/api/invite/info?t={token}").json()["role"] == role
    a = other.post("/api/invite/accept", json={"token": token, "name": name, "password": PW}, headers=H)
    assert a.status_code == 200, a.text
    assert other.post("/api/invite/accept", json={"token": token, "name": "Again", "password": PW}, headers=H).status_code == 400
    return other


def test_passwords_are_scrypt_hashes(isolated):
    from argus import people

    h = people.hash_password(PW)
    assert h.startswith("scrypt$") and PW not in h
    assert people.check_password(PW, h) and not people.check_password(PW + "x", h)


def test_invite_join_and_sign_in_by_name(web):  # noqa: F811
    from argus import people

    member = _join(web)
    me = member.get("/api/state").json()["me"]
    assert me["name"] == "Priya" and me["role"] == "member" and not me["can_approve"]
    fresh = TestClient(web.server.app, follow_redirects=False)
    assert fresh.post("/api/login", json={"name": "priya", "password": "wrong-password-123"}, headers=H).status_code == 401
    assert fresh.post("/api/login", json={"name": "Priya", "password": PW}, headers=H).status_code == 200
    stored = (web.server.st().get(people.KEY) or {})["items"][0]
    assert stored["pw"].startswith("scrypt$") and PW not in str(stored)


def test_member_role_is_enforced_by_the_server(web):  # noqa: F811
    member = _join(web)
    for method, path in [("get", "/api/connectors"), ("get", "/api/mcp"), ("get", "/api/memories"), ("get", "/api/profile"),
                         ("get", "/api/people"), ("post", "/api/team/settings"), ("get", "/api/security"),
                         ("post", "/api/outbox/1/approve"), ("get", "/api/graph"), ("get", "/api/browser"),
                         ("post", "/api/password"), ("delete", "/api/recipes/1"), ("post", "/api/pages")]:
        r = member.request(method.upper(), path, **({"json": {}, "headers": H} if method == "post" else {"headers": H}))
        assert r.status_code == 403, (method, path, r.status_code)
        assert "role" in r.json()["error"]
    for path in ("/api/board", "/api/drive", "/api/recipes", "/api/goals", "/api/conversations"):
        assert member.get(path).status_code == 200, path
    state = member.get("/api/state").json()
    assert state["profile"] == {"name": "Priya"} and state["memory_count"] == 0 and state["saved_keys"] == []


def test_approver_and_viewer(web):  # noqa: F811
    approver = _join(web, can_approve=True, name="Ana")
    assert approver.post("/api/pages", json={"title": "x", "text": "y"}, headers=H).status_code == 200
    viewer = _join(web, role="viewer", name="Vik")
    assert viewer.get("/api/board").status_code == 200
    assert viewer.post("/api/chat", json={"message": "hi"}, headers=H).status_code == 403
    assert viewer.post("/api/recipes", json={}, headers=H).status_code == 403


def test_admin_but_not_owner(web):  # noqa: F811
    admin = _join(web, role="admin", name="Sam")
    assert admin.get("/api/connectors").status_code == 200 and admin.get("/api/people").status_code == 200
    assert admin.post("/api/password", json={"current": "x", "new": "y" * 20}, headers=H).status_code == 403
    assert admin.get("/api/security/key").status_code == 403
    assert admin.post("/api/people/invite", json={"role": "admin"}, headers=H).status_code == 403  # only the owner makes admins
    assert admin.delete("/api/people/owner", headers=H).status_code == 400


def test_chats_are_private_to_each_person(web):  # noqa: F811
    from argus.webapp import server

    member = _join(web)
    server._save_conv({"id": "a" * 16, "title": "owner's chat", "messages": [], "display": []})
    server._save_conv({"id": "b" * 16, "title": "priya's chat", "messages": [], "display": [], "user": next(
        u["id"] for u in web.get("/api/people").json()["people"] if u["name"] == "Priya")})
    assert [c["title"] for c in member.get("/api/conversations").json()] == ["priya's chat"]
    assert [c["title"] for c in web.get("/api/conversations").json()] == ["owner's chat"]
    assert member.get("/api/conversations/" + "a" * 16).status_code == 404
    assert member.delete("/api/conversations/" + "a" * 16, headers=H).status_code == 404
    assert web.get("/api/conversations/" + "b" * 16).status_code == 404  # the owner doesn't read members' chats either


def test_member_chat_has_no_personal_tools(isolated):
    from argus import people, skills

    tools = people.chat_tools(list(skills.SKILLS))
    for t in ("remember", "recall", "read_email", "calendar_agenda", "run_shell", "read_file", "graph_search",
              "browser_open", "desktop_click", "search_my_notes"):
        assert t not in tools
    assert "web_search" in tools and "crm_find" in tools and "recipe_run" in tools


def test_member_chat_runs_as_a_guest(web, monkeypatch):  # noqa: F811
    from argus import agent, models
    from argus.webapp import server

    member = _join(web)
    seen = {}

    def fake_chat(self, text, attachments=None):
        seen["system"] = self.system()
        seen["tools"] = set(self.cfg.get("only_tools") or [])
        seen["memory"] = self.cfg.get("auto_memory")
        yield {"type": "text", "text": "hello"}

    monkeypatch.setattr(agent.Agent, "chat", fake_chat)
    monkeypatch.setattr(models, "is_allowed", lambda *a, **k: True)
    monkeypatch.setattr(server, "_brain", lambda *a, **k: "test/model")
    r = member.post("/api/chat", json={"message": "what's my wife's name?"}, headers=H)
    assert r.status_code == 200 and "hello" in r.text
    assert "Priya" in seen["system"] and "don't have the owner's personal" in seen["system"]
    assert "remember" not in seen["tools"] and "read_email" not in seen["tools"] and seen["memory"] is False


def test_removed_or_disabled_people_are_signed_out(web):  # noqa: F811
    member = _join(web)
    uid = next(u["id"] for u in web.get("/api/people").json()["people"] if u["name"] == "Priya")
    web.patch(f"/api/people/{uid}", json={"disabled": True}, headers=H)
    assert member.get("/api/board").status_code == 401
    web.patch(f"/api/people/{uid}", json={"disabled": False}, headers=H)
    assert member.get("/api/board").status_code == 200
    web.delete(f"/api/people/{uid}", headers=H)
    assert member.get("/api/board").status_code == 401


def test_changing_my_password_signs_out_other_sessions(web):  # noqa: F811
    member = _join(web)
    other = TestClient(web.server.app, follow_redirects=False)
    other.post("/api/login", json={"name": "Priya", "password": PW}, headers=H)
    assert member.post("/api/me/password", json={"current": "nope-nope-nope", "new": "x" * 14}, headers=H).status_code == 400
    assert member.post("/api/me/password", json={"current": PW, "new": "brand-new-password-1"}, headers=H).status_code == 200
    assert other.get("/api/board").status_code == 401


def test_a_members_job_runs_without_the_owners_personal_tools(web, monkeypatch):  # noqa: F811
    from argus import business, team

    member = _join(web)
    agent = next(a for a in web.get("/api/team").json()["agents"])["id"]
    r = member.post(f"/api/team/agents/{agent}/thread", json={"text": "summarise my inbox"}, headers=H)
    assert r.status_code == 200, r.text
    task = next(t for t in business.tasks() if t["id"] == r.json()["task"])
    assert task["source"] == "member" and task["by"] == "Priya"
    seen = {}

    def chat(self, prompt, attachments=None):
        seen["tools"] = set(self.cfg["only_tools"])
        seen["prompt"] = prompt
        yield {"type": "text", "text": "done"}

    monkeypatch.setattr(team.TeamAgent, "chat", chat)
    monkeypatch.setattr(team, "pick_brain", lambda a: "test/model")
    monkeypatch.setattr(team, "unmet", lambda a: [])
    team.run_agent(agent, task=task)
    for t in ("read_file", "search_my_notes", "ask_owner", "briefing", "check_inbox", "recall"):
        assert t not in seen["tools"]
    assert "make_pdf" in seen["tools"] and "Priya, a member of the owner's team" in seen["prompt"]
