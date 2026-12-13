"""Attack tests for the browser surface (argus-web)."""

import sys

import pytest
from fastapi.testclient import TestClient

ORIGIN = "http://testserver"
H = {"X-Argus": "1", "Origin": ORIGIN}


@pytest.fixture
def web(isolated):
    from argus import skills
    from argus.webapp import server

    server.STATE["hosts"] = {"testserver"}
    server.STATE["origins"] = {ORIGIN}
    server.LOGIN_FAILS.clear()
    c = TestClient(server.app, follow_redirects=False)
    c.server = server
    c.password = skills.store().secret("web_password")
    return c


def login(c):
    r = c.post("/api/login", json={"password": c.password}, headers=H)
    assert r.status_code == 200
    return r


def test_everything_requires_sign_in(web):
    assert web.get("/").status_code == 303 and web.get("/").headers["location"] == "/login"
    for path in ["/api/state", "/api/conversations", "/api/memories", "/api/profile", "/api/security", "/api/notes"]:
        assert web.get(path).status_code == 401, path
    assert web.get("/login").status_code == 200


def test_login_cookie_is_locked_down(web):
    assert web.post("/api/login", json={"password": "nope"}, headers=H).status_code == 401
    cookie = login(web).headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert web.get("/api/state").status_code == 200


def test_login_rate_limited(web):
    for _ in range(10):
        web.post("/api/login", json={"password": "wrong"}, headers=H)
    assert web.post("/api/login", json={"password": web.password}, headers=H).status_code == 429


def test_dns_rebinding_blocked(web):
    login(web)
    assert web.get("/api/state", headers={"Host": "evil.example"}).status_code == 421


@pytest.mark.parametrize("headers", [{"Origin": ORIGIN}, {"X-Argus": "1"}, {"X-Argus": "1", "Origin": "https://evil.example"}])
def test_cross_site_writes_blocked_even_when_signed_in(web, headers):
    login(web)
    r = web.post("/api/memories", json={"fact": "planted by a malicious site"}, headers=headers)
    assert r.status_code == 403
    assert web.get("/api/memories").json() == []


def test_security_headers(web):
    r = web.get("/login")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "img-src 'self' data: blob:" in csp and "frame-ancestors 'none'" in csp
    assert r.headers["x-frame-options"] == "DENY" and r.headers["referrer-policy"] == "no-referrer"


def test_magic_link_is_single_use(web):
    link = web.server.magic_link(7860).split("7860", 1)[1]
    assert web.get(link).status_code == 303 and web.get("/api/state").status_code == 200
    web.cookies.clear()
    assert "expired" in web.get(link).headers["location"]


def test_logout_kills_session(web):
    login(web)
    web.post("/api/logout", json={}, headers=H)
    assert web.get("/api/state").status_code == 401


def test_path_traversal_blocked(web):
    login(web)
    for p in ["/static/../server.py", "/static/..%2fserver.py", "/static/vendor/../../server.py"]:
        assert web.get(p).status_code == 404, p
    for p in ["/api/images/..%2f..%2fprofile.enc", "/api/images/../secrets.enc", "/api/images/x.enc"]:
        assert web.get(p).status_code == 404, p


def test_upload_rejects_secret_files(web):
    login(web)
    r = web.post("/api/upload", files={"file": (".env", b"OPENAI_API_KEY=sk-proj-" + b"x" * 40)}, headers=H)
    assert r.status_code == 400
    r = web.post("/api/upload", files={"file": ("../../evil.txt", b"hello")}, headers=H)
    assert r.status_code == 200 and "/" not in r.json()["name"] and ".uploads" in r.json()["path"]


def test_memory_and_profile_refuse_secrets(web):
    login(web)
    assert web.post("/api/memories", json={"fact": "key AKIAABCDEFGHIJKLMNOP"}, headers=H).status_code == 400
    prof = web.post("/api/profile", json={"name": "Sam", "notes": "ghp_" + "a" * 36}, headers=H).json()
    assert prof.get("name") == "Sam" and "notes" not in prof


def test_password_change_requires_current_and_revokes_sessions(web):
    login(web)
    assert web.post("/api/password", json={"current": "x", "new": "a-much-longer-password"}, headers=H).status_code == 401
    assert web.post("/api/password", json={"current": web.password, "new": "short"}, headers=H).status_code == 400
    assert web.post("/api/password", json={"current": web.password, "new": "a-much-longer-password"}, headers=H).status_code == 200
    assert web.get("/api/state").status_code == 401


def test_conversation_ids_validated(web):
    login(web)
    assert web.get("/api/conversations/../../secrets").status_code == 404
    assert web.delete("/api/conversations/abc", headers=H).status_code == 400


def test_public_url_mode_accepts_only_that_https_origin(web):
    srv = web.server
    try:
        srv.configure_access(7860, "https://argus.tail1234.ts.net")
        assert srv.STATE["hosts"] == {"argus.tail1234.ts.net", "argus.tail1234.ts.net:443"} and srv.STATE["secure"]
        c = TestClient(srv.app, base_url="https://argus.tail1234.ts.net", follow_redirects=False)
        hdr = {"X-Argus": "1", "Origin": "https://argus.tail1234.ts.net"}
        r = c.post("/api/login", json={"password": web.password}, headers=hdr)
        assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()
        assert "max-age" in r.headers.get("strict-transport-security", "")
        assert c.get("/api/state").status_code == 200
        assert c.post("/api/prefs", json={}, headers={"X-Argus": "1", "Origin": "http://argus.tail1234.ts.net"}).status_code == 403
        evil = TestClient(srv.app, base_url="https://evil.example")
        assert evil.get("/api/state").status_code == 421  # DNS rebinding / wrong host
        for bad in ("http://argus.example.com", "https://argus.example.com/path", "https://u:p@argus.example.com"):
            with pytest.raises(ValueError):
                srv.configure_access(7860, bad)
        with pytest.raises(ValueError, match="needs --public-url"):
            srv.configure_access(7860, "", "0.0.0.0")
    finally:
        srv.STATE.update(hosts={"testserver"}, origins={ORIGIN}, secure=False)


def test_first_run_password_setup_works_once(web):
    assert web.get("/api/login/info").json() == {"first_run": True}  # public, and says nothing else
    login(web)
    assert web.get("/api/state").json()["password_chosen"] is False
    assert web.post("/api/password/setup", json={"new": "short"}, headers=H).status_code == 400
    r = web.post("/api/password/setup", json={"new": "maple-river-quartz-otter-42"}, headers=H)
    assert r.status_code == 200 and "argus_session" in r.headers["set-cookie"]
    assert web.get("/api/state").json()["password_chosen"] is True  # this browser stays signed in
    assert web.get("/api/login/info").json() == {"first_run": False}
    # a second "setup" can't take over the password: changing it needs the current one
    assert web.post("/api/password/setup", json={"new": "someone-else-entirely-99"}, headers=H).status_code == 409
    web.cookies.clear()
    assert web.post("/api/login", json={"password": "maple-river-quartz-otter-42"}, headers=H).status_code == 200


def test_password_setup_needs_sign_in_and_same_origin(web):
    assert web.post("/api/password/setup", json={"new": "maple-river-quartz-otter-42"}, headers=H).status_code == 401
    login(web)
    bad = {"X-Argus": "1", "Origin": "https://evil.example"}
    assert web.post("/api/password/setup", json={"new": "maple-river-quartz-otter-42"}, headers=bad).status_code == 403


def test_board_shows_queued_waiting_and_finished_work(web):
    from argus import business, team

    login(web)
    business.queue_task("research", "Compare three CRMs for a small agency")
    business.set_context(agent="sales", tainted=False, run_id="r1")
    business.ask_owner("Which city should we target first?")
    team._save_run({"id": "run00001", "agent": "research", "kind": "task", "task_id": None, "status": "ok",
                    "started": "2026-12-01T09:00:00", "finished": "2026-12-01T09:05:00",
                    "report": "## Lisbon hotel report\n\nThree boutique hotels need online booking. Saved: [/api/files/Lisbon_Report.pdf](/api/files/Lisbon_Report.pdf)",
                    "steps": [], "outbox": [], "tainted": False})
    d = web.get("/api/board").json()
    cols = d["columns"]
    assert [c["title"] for c in cols["todo"]] == ["Compare three CRMs for a small agency"]
    assert cols["needs"][0]["title"].startswith("Which city") and cols["needs"][0]["kind"] == "approval"
    done = cols["done"][0]
    assert done["title"] == "Lisbon hotel report" and done["files"] == ["Lisbon_Report.pdf"] and done["status"] == "ok"
    assert "boutique hotels" in done["summary"] and "#" not in done["summary"]
    assert any(p["id"] == "company" for p in d["projects"])
    assert web.get("/api/board", params={"q": "nothing-matches-this"}).json()["columns"]["done"] == []


def test_claude_status_is_cached_and_survives_a_failed_check(monkeypatch):
    from argus import auth, models

    calls = []

    class Out:
        def __init__(self, s): self.stdout = s

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if len(calls) == 1:
            return Out('{"loggedIn": true, "email": "me@example.com"}')
        raise TimeoutError("keychain prompt")

    monkeypatch.setattr(auth.shutil, "which", lambda name: "/usr/local/bin/claude")
    monkeypatch.setattr(auth.subprocess, "run", fake_run)
    auth._CLAUDE.update(at=0.0, data=None)
    assert auth.claude_status()["loggedIn"] is True
    assert auth.claude_status()["loggedIn"] is True and len(calls) == 1  # cached
    assert auth.claude_status(fresh=True)["loggedIn"] is True  # the check failed: keep the last good answer
    auth._CLAUDE.update(at=0.0, data=None)
    assert auth.claude_status(fresh=True) == {"installed": True, "loggedIn": False, "unknown": True}
    monkeypatch.setattr(auth, "ollama_models", lambda: [])
    monkeypatch.setattr(auth, "chatgpt_status", lambda: False)
    claude = models.picker()[0]  # an unknown sign-in still offers Claude, with its models
    assert claude["id"] == "claude" and claude["detail"] == "checking sign-in"
    assert [m["value"] for m in claude["models"]] == ["claude-code/opus", "claude-code/sonnet", "claude-code/fable", "claude-code/haiku"]
    assert claude["models"][0]["note"] == "Default" and claude["models"][2]["note"] == "Requires usage credits"
    auth._CLAUDE.update(at=0.0, data=None)


def test_menu_is_yours_and_leads_is_hidden_by_default(web):
    login(web)
    menu = web.get("/api/state").json()["menu"]
    assert [m["id"] for m in menu if m["show"]] == ["chat", "team", "board", "approvals", "drive"]
    items = [{"id": "board", "kind": "view", "show": True},
             {"id": "c_writer1", "kind": "chat", "label": "Writing coach", "icon": "edit", "persona": "teacher",
              "prompt": "Help me write LinkedIn posts in my voice."},
             {"id": "chat", "kind": "view", "show": False}]
    r = web.post("/api/menu", json={"items": items}, headers=H).json()
    ids = [m["id"] for m in r["menu"]]
    assert ids[:3] == ["board", "c_writer1", "chat"] and {"team", "approvals", "leads"} <= set(ids)  # never lost
    assert not next(m for m in r["menu"] if m["id"] == "team")["show"]
    for bad in ([{"id": "evil", "kind": "view"}], [{"id": "c_x", "kind": "script"}], [{"id": "../x", "kind": "chat"}], "nope"):
        assert web.post("/api/menu", json={"items": bad}, headers=H).status_code == 400
    assert web.post("/api/menu", json={"reset": True}, headers=H).json()["menu"][0]["id"] == "chat"


def test_purpose_chat_instructions_reach_the_model(web, monkeypatch):
    from argus import agent as agent_mod

    login(web)
    web.post("/api/menu", json={"items": [{"id": "c_writer1", "kind": "chat", "label": "Writer", "icon": "edit",
                                           "prompt": "Always answer as a haiku."}]}, headers=H)
    seen = {}

    def fake_chat(self, text, attachments=None):
        seen["system"] = self.system()
        yield {"type": "text", "text": "ok"}

    monkeypatch.setattr(agent_mod.Agent, "chat", fake_chat)
    monkeypatch.setattr(web.server.models, "picker", lambda *a, **k: [{"id": "local", "name": "Local", "kind": "local",
                        "models": [{"value": "ollama_chat/test", "label": "test", "note": ""}], "more": 0}])
    r = web.post("/api/chat", json={"message": "hi", "model": "ollama_chat/test", "purpose": "c_writer1"}, headers=H)
    assert r.status_code == 200 and "Always answer as a haiku." in seen["system"]


def test_chat_only_accepts_connected_brains_and_valid_effort(web, monkeypatch):
    login(web)
    monkeypatch.setattr(web.server.models, "picker", lambda *a, **k: [{"id": "claude", "name": "Claude", "kind": "subscription",
                        "models": [{"value": "claude-code/opus", "label": "Opus 5.5", "note": "Default"}], "more": 0}])
    r = web.post("/api/chat", json={"message": "hi", "model": "claude-code/--dangerously-skip-permissions"}, headers=H)
    assert r.status_code == 400
    assert web.post("/api/prefs", json={"effort": "max"}, headers=H).status_code == 200
    assert web.get("/api/state").json()["effort"] == "max"
    web.post("/api/prefs", json={"effort": "--yolo"}, headers=H)
    assert web.get("/api/state").json()["effort"] == "max"  # unknown values are ignored


def test_model_names_and_featured_models_come_from_the_catalog(monkeypatch):
    from argus import models

    assert models.pretty("claude-opus-5-5") == "Opus 5.5"
    assert models.pretty("chatgpt/gpt-6.2-sol") == "GPT-6.2 Sol"
    assert models.pretty("moonshot/kimi-k3.1-pro") == "Kimi K3.1 Pro"
    assert models.pretty("zai/glm-5.3") == "GLM-5.3"
    assert models.pretty("deepseek/deepseek-v4-pro") == "DeepSeek V4 Pro"
    feat = models._featured(["dashscope/glm-5.2", "dashscope/qwen-max-2025-01-25", "dashscope/qwen-max", "dashscope/qwen-plus"],
                            family=models.OWN_FAMILY["dashscope"])
    assert feat == ["dashscope/qwen-max", "dashscope/qwen-plus"]  # own family, no dated snapshots
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    for env in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "XAI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    groups = models.picker(claude={"loggedIn": False}, chatgpt=False, local=[])
    ds = next(g for g in groups if g["id"] == "deepseek")
    assert ds["region"] == "China" and ds["models"] and ds["models"][0]["note"] == "Default"
    assert models.is_allowed(ds["models"][0]["value"], groups)
    assert not models.is_allowed("openai/gpt-6.2-sol", groups)  # no OpenAI key: not connected
    assert not models.is_allowed("--model=x", groups) and not models.is_allowed("deepseek/a b", groups)


def _local(web):
    from fastapi.testclient import TestClient

    c = TestClient(web.server.app, follow_redirects=False, client=("127.0.0.1", 50000))
    web.server.HELP_HITS.clear()
    return c


def test_first_run_password_can_be_shown_only_locally_and_only_once(web):
    c = _local(web)
    info = c.get("/api/login/info").json()
    assert info["first_run"] and info["can_reveal"] and info["command"].endswith("--show-password")
    assert "password" not in info and web.password not in str(info)  # info never carries the password
    r = c.post("/api/login/reveal", headers=H)
    assert r.status_code == 200 and r.json()["password"] == web.password
    # through a tunnel or proxy (forwarding headers) it is not "local"
    assert c.post("/api/login/reveal", headers={**H, "X-Forwarded-For": "203.0.113.9"}).status_code == 403
    # a cross-site page can't trigger it
    assert c.post("/api/login/reveal", headers={"X-Argus": "1", "Origin": "https://evil.example"}).status_code == 403
    # another machine (not loopback) gets no helpers at all
    assert "command" not in web.get("/api/login/info").json()
    assert web.post("/api/login/reveal", headers=H).status_code == 403
    # once you choose your own password, it is never shown again
    login(web)
    web.post("/api/password/setup", json={"new": "maple-river-quartz-otter-42"}, headers=H)
    assert c.post("/api/login/reveal", headers=H).status_code == 403
    assert _local(web).get("/api/login/info").json()["can_reveal"] is False


def test_sign_in_helpers_are_rate_limited_and_off_behind_public_url(web):
    c = _local(web)
    codes = [c.post("/api/login/link", headers=H).status_code for _ in range(8)]
    assert codes[:6] == [200] * 6 and codes[-1] == 429
    web.server.STATE["secure"] = True  # --public-url mode
    try:
        web.server.HELP_HITS.clear()
        assert c.post("/api/login/reveal", headers=H).status_code == 403
        assert "command" not in c.get("/api/login/info").json()
    finally:
        web.server.STATE["secure"] = False


def test_terminal_command_points_at_this_install(web, monkeypatch, tmp_path):
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "my argus"))
    cmd = web.server.terminal_command()
    if sys.platform == "win32":  # PowerShell syntax
        assert cmd.startswith("$env:ARGUS_DATA_DIR='") and cmd.endswith("argus-web.exe' --show-password")
    else:
        assert cmd.startswith("ARGUS_DATA_DIR=") and "'" in cmd and cmd.endswith("argus-web --show-password")


def test_menu_saved_before_drive_moves_engine_pages_out(web):
    login(web)
    old = [{"id": v, "kind": "view", "show": True} for v in ("chat", "team", "board", "approvals", "browser", "graph", "autopilot")]
    web.server.st().update("prefs", lambda p: p.update(menu=old), {})
    shown = [m["id"] for m in web.get("/api/state").json()["menu"] if m["show"]]
    assert shown == ["chat", "team", "board", "approvals", "drive"]


def test_drive_lists_reports_files_and_attachments(web, tmp_path, monkeypatch):
    from argus import drive, documents, reports

    login(web)
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(documents, "output_dir", lambda: out)
    (out / "Market_report.pdf").write_bytes(b"%PDF-1.4 x")
    (drive.uploads_dir() / "abcdef12-contract.docx").write_bytes(b"doc")
    reports.archive({"id": "r1", "agent": "researcher", "kind": "task", "started": "2026-12-01T09:00:00",
                     "finished": "2026-12-01T09:05:00", "status": "ok",
                     "report": "# Market report\nDone. /api/files/Market_report.pdf"})
    d = web.get("/api/drive?by=type").json()
    assert d["counts"] == {"report": 1, "file": 1, "upload": 1}
    rows = [i for g in d["groups"] for i in g["items"]]
    pdf = next(i for i in rows if i["type"] == "file")
    assert pdf["report"] == "r1" and pdf["agent"] == "researcher"
    up = next(i for i in rows if i["type"] == "upload")
    assert up["name"] == "contract.docx" and web.get(up["url"]).content == b"doc"
    assert web.get("/api/drive?q=market&kind=reports").json()["total"] == 1
    assert web.get("/api/drive/upload/..%2F..%2Fetc%2Fpasswd").status_code == 404
    r = web.post("/api/drive", files={"file": ("notes.txt", b"hello")}, headers=H).json()
    assert r["name"] == "notes.txt" and (out / "notes.txt").read_bytes() == b"hello"
    assert web.post("/api/drive", files={"file": ("notes.txt", b"again")}, headers=H).json()["name"] == "notes (2).txt"
    assert "error" in web.post("/api/drive", files={"file": ("x.sh", b"rm -rf")}, headers=H).json()


def test_write_your_own_skill_and_browser_settings(web):
    login(web)
    r = web.post("/api/skills", json={"name": "invoice-check", "description": "Use when checking this week's invoices",
                                       "instructions": "1. List invoices\n2. Flag overdue"}, headers=H).json()
    assert r["name"] == "invoice-check" and r["custom"]
    assert "error" in web.post("/api/skills", json={"name": "Bad Name", "description": "x", "instructions": "y"}, headers=H).json()
    b = web.get("/api/browser/settings").json()
    assert b["max_sessions"] == 10 and not b["autonomous"]
    b = web.patch("/api/browser/settings", json={"max_sessions": 99, "autonomous": True, "channel": "nope"}, headers=H).json()
    assert b["max_sessions"] == 30 and b["autonomous"] and b["channel"] == "auto"
    assert web.get("/api/security/key").json()["backend"] in ("file", "keyring")


def test_pages_carry_the_version_so_updates_never_run_cached_scripts(web):
    from argus import __version__

    login(web)
    r = web.get("/")
    assert f"/static/app.js?v={__version__}" in r.text and "__V__" not in r.text
    assert "apple-touch-icon" in r.text and r.headers["cache-control"] == "no-cache"
    assert web.get("/static/icon.png").status_code == 200


def test_review_reports_read_as_words():
    from argus.drive import _excerpt, _title
    from argus.webapp.server import _summary, _task_title

    assert _title("APPROVE\nGood list, sources cited.") == "Review: approved. Good list, sources cited."
    assert _title("REVISE\nAdd sources.\nMore detail") == "Review: changes asked. Add sources."
    assert _excerpt("REVISE\nAdd sources.\nMore detail") == "More detail"
    assert _title("Approved the plan today") == "Approved the plan today"
    assert _summary("APPROVE\nGood list.") == "Approved. Good list."
    step = ("You are working on one step of a longer goal (goal #3: Win 3 Berlin agency clients).\n"
            "Your step (step 2 of 5): Research the top 5\n")
    title, sub = _task_title(step)
    assert "Research the top 5" in title and "step 2 of 5" in sub
