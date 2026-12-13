"""Argus as an MCP client: servers you connect become tools, behind the same approval rules as every other tool."""
import json
import sys
from pathlib import Path

import pytest

FIXTURE = str(Path(__file__).with_name("mcp_fixture_server.py"))
SECRET = "fixture-token-abcdef123456"


@pytest.fixture
def fx(isolated, tmp_path):
    from argus import mcpclient

    notes = tmp_path / "notes.txt"
    mcpclient.save_server({"name": "Fixture Box", "command": sys.executable, "args": [FIXTURE],
                           "env": {"FIXTURE_NOTES": str(notes), "FIXTURE_TOKEN": SECRET}})
    view = mcpclient.refresh("fixture_box")
    yield view, notes
    mcpclient.close()


def test_names_are_valid_tool_names():
    from argus import mcpclient

    assert mcpclient.tool_name("My GitHub!", "create-issue") == "mcp__my_github__create_issue"
    long = mcpclient.tool_name("a" * 40, "b" * 60)
    assert len(long) <= 64 and long.startswith("mcp__")
    assert long != mcpclient.tool_name("a" * 40, "b" * 59 + "c")


def test_parse_config_formats():
    from argus import mcpclient

    claude = '{"mcpServers": {"notion": {"command": "npx", "args": ["-y", "x"], "env": {"K": "v"}}, "ctx": {"url": "https://a.b/mcp"}}}'
    got = {s["name"]: s for s in mcpclient.parse_config(claude)}
    assert got["notion"]["command"] == "npx" and got["notion"]["env"] == {"K": "v"} and got["ctx"]["url"] == "https://a.b/mcp"
    vscode = '{"mcp": {"servers": {"gh": {"type": "http", "url": "https://x.y/mcp", "headers": {"Authorization": "Bearer t"}}}}}'
    assert mcpclient.parse_config(vscode)[0]["headers"] == {"Authorization": "Bearer t"}
    assert mcpclient.parse_config('{"name": "one", "command": "uvx", "args": ["a"]}')[0]["name"] == "one"
    for bad in ("not json", "[]", '{"x": 1}'):
        with pytest.raises(ValueError):
            mcpclient.parse_config(bad)


def test_server_validation(isolated):
    from argus import mcpclient

    with pytest.raises(ValueError):
        mcpclient.save_server({"name": "x"})  # neither command nor url
    with pytest.raises(ValueError):
        mcpclient.save_server({"name": "x", "url": "http://example.com/mcp"})  # remote must be https
    with pytest.raises(ValueError):
        mcpclient.save_server({"name": "", "command": "npx"})
    assert mcpclient.save_server({"name": "loc", "url": "http://localhost:8000/mcp"})["transport"] == "http"


def test_tools_register_with_server_schema_and_risk(fx):
    from argus import security, skills

    view, _ = fx
    assert not view["error"], view["error"]
    names = {t["name"]: t for t in view["tools"]}
    assert names["add"]["read_only"] and not names["save_note"]["read_only"]
    schema = skills.tool_schema(skills.SKILLS["mcp__fixture_box__add"])
    assert schema["function"]["parameters"]["required"] == ["a", "b"]
    assert security.TOOL_RISK["mcp__fixture_box__add"] == "net"
    assert security.TOOL_RISK["mcp__fixture_box__save_note"] == "mcp"
    cfg = skills._cfg()
    assert security.decide("mcp__fixture_box__add", "{}", cfg, False)[0] == "allow"
    decision, why = security.decide("mcp__fixture_box__save_note", "{}", cfg, False)
    assert decision == "ask" and "fixture_box" in why


def test_calls_run_fence_and_redact(fx):
    from argus import skills

    _, notes = fx
    out = skills.call_skill("mcp__fixture_box__add", json.dumps({"a": 2, "b": 40}))
    assert "42" in out and "untrusted_content" in out
    assert "saved" in skills.call_skill("mcp__fixture_box__save_note", {"text": "hello"})
    assert notes.read_text() == "hello\n"
    who = skills.call_skill("mcp__fixture_box__whoami", {})
    assert SECRET not in who and "REDACTED" in who
    assert "reported an error" in skills.call_skill("mcp__fixture_box__broken", {})


def test_secret_never_allowed_in_arguments(fx):
    from argus import security, skills

    d, _ = security.decide("mcp__fixture_box__add", json.dumps({"a": SECRET}), skills._cfg(), False)
    assert d == "deny"


def test_modes_and_disabled_tools(fx):
    from argus import mcpclient, security, skills

    mcpclient.update_server("fixture_box", mode="read")
    assert "mcp__fixture_box__add" in skills.SKILLS and "mcp__fixture_box__save_note" not in skills.SKILLS
    mcpclient.update_server("fixture_box", mode="auto", disabled_tools=["broken"])
    assert "mcp__fixture_box__broken" not in skills.SKILLS
    cfg = skills._cfg()
    assert security.decide("mcp__fixture_box__save_note", "{}", cfg, False)[0] == "allow"
    assert security.decide("mcp__fixture_box__save_note", "{}", cfg, True)[0] == "ask"  # after untrusted content
    mcpclient.update_server("fixture_box", enabled=False)
    assert not any(n.startswith("mcp__fixture_box__") for n in skills.SKILLS)


def test_secrets_kept_when_blank_and_hidden_from_ui(fx):
    from argus import mcpclient

    spec = mcpclient.get_server("fixture_box")
    pub = mcpclient.public(spec)
    assert pub["env"]["FIXTURE_TOKEN"] == "•••" and SECRET not in json.dumps(pub)
    mcpclient.save_server({**spec, "env": {**spec["env"], "FIXTURE_TOKEN": ""}})
    assert mcpclient.get_server("fixture_box")["env"]["FIXTURE_TOKEN"] == SECRET


def test_remove_and_never_shadow_builtin(fx):
    from argus import mcpclient, skills

    assert mcpclient.remove_server("fixture_box")
    assert not any(n.startswith("mcp__fixture_box__") for n in skills.SKILLS)
    assert not mcpclient.remove_server("fixture_box")


def test_broken_server_reports_error(isolated):
    from argus import mcpclient

    mcpclient.save_server({"name": "nope", "command": "argus-no-such-command-xyz"})
    v = mcpclient.refresh("nope")
    assert v["error"] and "installed" in v["error"]
    mcpclient.close()


def test_web_api_add_list_remove(isolated):
    from fastapi.testclient import TestClient

    from argus.webapp import server

    from test_webapp import H, ORIGIN, login  # noqa: F401

    server.STATE["hosts"] = {"testserver"}
    server.STATE["origins"] = {ORIGIN}
    server.LOGIN_FAILS.clear()
    from argus import skills

    local = TestClient(server.app, follow_redirects=False, client=("127.0.0.1", 50000))
    local.password = skills.store().secret("web_password")
    login(local)
    cfg = json.dumps({"mcpServers": {"fx": {"command": sys.executable, "args": [FIXTURE], "env": {"FIXTURE_TOKEN": SECRET}}}})
    r = local.post("/api/mcp", json={"config": cfg}, headers=H).json()
    assert r["added"] == ["fx"] and len(r["servers"][0]["tools"]) == 4 and SECRET not in json.dumps(r)
    assert local.patch("/api/mcp/fx", json={"mode": "read"}, headers=H).json()["servers"][0]["mode"] == "read"
    assert local.delete("/api/mcp/fx", headers=H).json()["servers"] == []

    remote = TestClient(server.app, follow_redirects=False, client=("203.0.113.5", 50000))
    remote.password = local.password
    login(remote)
    r = remote.post("/api/mcp", json={"name": "x", "command": "npx"}, headers=H)
    assert r.status_code == 403  # a local program can only be set up from this computer
    from argus import mcpclient

    mcpclient.close()
