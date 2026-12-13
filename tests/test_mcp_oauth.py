"""Signing in to remote MCP servers with OAuth: registration, PKCE, the callback, refresh, sign-out, redaction."""
import time

import httpx
import pytest

from tests import mcp_oauth_fixture


@pytest.fixture
def oauth_server():
    url, provider, stop = mcp_oauth_fixture.start()
    yield url, provider
    stop()


def _approve(sign_in_url: str) -> dict:
    """What the browser does: open the sign-in page, which (after Allow) redirects to Argus's callback."""
    r = httpx.get(sign_in_url, follow_redirects=False)
    assert r.status_code in (302, 303, 307), r.text
    from urllib.parse import parse_qs, urlparse

    q = parse_qs(urlparse(r.headers["location"]).query)
    return {k: v[0] for k, v in q.items()}


def test_server_needing_sign_in_is_detected(isolated, oauth_server):
    from argus import mcpclient

    url, _ = oauth_server
    mcpclient.save_server({"name": "secure", "url": url})
    view = mcpclient.refresh("secure")
    assert view["needs_signin"] and not view["signed_in"] and not view["tools"]
    assert "sign in" in view["error"].lower()
    mcpclient.close()


def test_sign_in_end_to_end(isolated, oauth_server):
    from argus import mcpclient, security, skills

    url, provider = oauth_server
    mcpclient.save_server({"name": "secure", "url": url})
    start = mcpclient.start_sign_in("secure", "http://127.0.0.1:7860" + mcpclient.CALLBACK_PATH)
    assert start["url"].startswith(url.rsplit("/", 1)[0] + "/authorize")
    assert "code_challenge=" in start["url"] and "state=" in start["url"]
    assert mcpclient.public(mcpclient.get_server("secure"))["signin_pending"]

    q = _approve(start["url"])
    with pytest.raises(ValueError):
        mcpclient.finish_sign_in("wrong-state", q["code"])  # a forged callback is refused
    assert mcpclient.finish_sign_in(q["state"], q["code"]) == "secure"
    view = mcpclient.wait_sign_in("secure", 30)
    assert view["signed_in"] and not view["needs_signin"] and not view["error"]
    assert [t["name"] for t in view["tools"]] == ["secret_number"]
    with pytest.raises(ValueError):
        mcpclient.finish_sign_in(q["state"], q["code"])  # single use

    # the tool works, and the token is a secret: never shown, never accepted as an argument
    assert skills.SKILLS["mcp__secure__secret_number"]() == "42"
    token = (skills.store().get(mcpclient.OAUTH_KEY) or {})["secure"]["tokens"]["access_token"]
    assert token not in security.redact(f"leak {token}")
    assert "access_token" not in str(view)

    # a new process (no connection, tokens from the store) still works
    mcpclient.close()
    assert mcpclient.call("secure", "secret_number", {}) == "42"

    # the access token expires: Argus refreshes it without asking
    mcpclient.close()
    skills.store().update(mcpclient.OAUTH_KEY, lambda d: d["secure"].update(expires_at=time.time() - 5), {})
    before = provider.refreshed
    assert mcpclient.call("secure", "secret_number", {}) == "42"
    assert provider.refreshed == before + 1

    # signing out forgets the tokens; calls then say to sign in again (they never hang waiting for a browser)
    view = mcpclient.sign_out("secure")
    assert not view["signed_in"] and view["needs_signin"]
    out = mcpclient.call("secure", "secret_number", {})
    assert "sign in" in out.lower()
    mcpclient.close()


def test_removing_a_server_forgets_its_sign_in(isolated, oauth_server):
    from argus import mcpclient, skills

    url, _ = oauth_server
    mcpclient.save_server({"name": "secure", "url": url})
    q = _approve(mcpclient.start_sign_in("secure")["url"])
    mcpclient.finish_sign_in(q["state"], q["code"])
    assert mcpclient.wait_sign_in("secure", 30)["signed_in"]
    mcpclient.remove_server("secure")
    assert "secure" not in (skills.store().get(mcpclient.OAUTH_KEY) or {})
    mcpclient.close()


def test_own_oauth_client_secret_is_kept_and_masked(isolated):
    from argus import mcpclient

    mcpclient.save_server({"name": "gh", "url": "https://example.com/mcp",
                           "oauth_client": {"client_id": "abc", "client_secret": "s3cret-value-123456"}})
    mcpclient.save_server({"name": "gh", "url": "https://example.com/mcp", "oauth_client": {"client_id": "abc"}})
    assert mcpclient.get_server("gh")["oauth_client"]["client_secret"] == "s3cret-value-123456"
    assert mcpclient.public(mcpclient.get_server("gh"))["oauth_client"]["client_secret"] == "•••"


def test_cli_login_uses_its_own_callback_listener(isolated, oauth_server, monkeypatch):
    """`argus mcp login`: the browser (here: httpx) follows the sign-in page back to a one-time local listener."""
    import threading
    import webbrowser

    from argus import cli, mcpclient

    url, _ = oauth_server
    mcpclient.save_server({"name": "secure", "url": url})

    def browser(u):
        def go():
            r = httpx.get(u, follow_redirects=False)
            httpx.get(r.headers["location"])  # the callback, on the CLI's listener
        threading.Thread(target=go, daemon=True).start()
        return True

    monkeypatch.setattr(webbrowser, "open", browser)
    view = cli._mcp_login("secure")
    assert view["signed_in"] and [t["name"] for t in view["tools"]] == ["secret_number"]
    mcpclient.close()
