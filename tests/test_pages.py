"""Shareable pages: unguessable links, safe rendering, revocation, and recipe pages that keep one link."""
import pytest
from fastapi.testclient import TestClient

from tests.test_webapp import H, login, web  # noqa: F401  (the signed-out/in web client)


def test_rendering_is_safe(isolated):
    from argus import pages

    doc = pages.render("Q3 <b>numbers</b>", "# Hi\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n\n"
                       "![pixel](https://tracker.example/p.gif)\n\n[ok](https://example.com) [bad](javascript:alert(1))\n\n"
                       "| a | b |\n|---|---|\n| 1 | 2 |")
    assert "<script" not in doc and "<img" not in doc  # no tag survives...
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in doc and "&lt;img src=x onerror=alert(1)&gt;" in doc  # ...shown as text
    assert "Q3 &lt;b&gt;numbers" in doc
    assert "[image: pixel https://tracker.example/p.gif]" in doc  # images are never loaded
    assert 'href="https://example.com"' in doc and 'href="javascript' not in doc
    assert "<table>" in doc and 'rel="noopener noreferrer nofollow"' in doc


def test_links_turn_off_rotate_and_delete(isolated):
    from argus import pages

    p = pages.publish("Report", "Hello **world**")
    assert len(p["token"]) >= 40
    assert pages.by_token(p["token"])["id"] == p["id"] and pages.get(p["id"])["views"] == 1
    assert pages.by_token(p["token"][:-1] + "x") is None
    pages.set_enabled(p["id"], False)
    assert pages.by_token(p["token"]) is None
    pages.set_enabled(p["id"], True)
    newp = pages.new_link(p["id"])
    assert pages.by_token(p["token"]) is None and pages.by_token(newp["token"])
    pages.delete(p["id"])
    assert pages.by_token(newp["token"]) is None and pages.html_of(p["id"]) == ""
    with pytest.raises(pages.PageError):
        pages.publish("Empty", "   ")


def test_recipe_page_keeps_one_link(isolated):
    from argus import pages

    r = {"id": 7, "title": "Weekly revenue", "runs": []}
    run1 = {"finished": "2026-12-07T09:05:00", "result": "Revenue: **$10k**", "status": "ok"}
    p1 = pages.publish_recipe_run(r, run1)
    r["runs"] = [{"finished": "2026-12-14T09:05:00", "status": "ok"}, run1]
    p2 = pages.publish_recipe_run(r, {"finished": "2026-12-14T09:05:00", "result": "Revenue: **$12k**", "status": "ok", "tainted": True})
    assert p1["id"] == p2["id"] and p1["token"] == p2["token"]
    doc = pages.html_of(p1["id"])
    assert "$12k" in doc and "$10k" not in doc and "2026-12-07 09:05" in doc and "outside sources" in doc


def test_public_route_needs_no_sign_in_and_is_sandboxed(web):  # noqa: F811
    from argus import pages

    p = pages.publish("Shared", "Visible to anyone with the link")
    r = web.get(f"/p/{p['token']}")  # not signed in
    assert r.status_code == 200 and "Visible to anyone" in r.text
    csp = r.headers["content-security-policy"]
    assert csp.startswith("sandbox") and "default-src 'none'" in csp and "script" not in csp
    assert r.headers["x-robots-tag"].startswith("noindex") and r.headers["referrer-policy"] == "no-referrer"
    assert web.get("/p/not-a-real-token").status_code == 404
    pages.set_enabled(p["id"], False)
    assert web.get(f"/p/{p['token']}").status_code == 404
    assert web.get("/api/pages").status_code == 401  # managing pages needs a sign-in


def test_pages_api(web):  # noqa: F811
    login(web)
    r = web.post("/api/pages", json={"title": "Notes", "text": "Some **text**"}, headers=H).json()
    p = r["page"]
    assert p["url"].endswith("/p/" + p["url"].rsplit("/", 1)[1]) and "token" not in p and r["public"] is False
    d = web.get(f"/api/pages/{p['id']}/download")
    assert d.status_code == 200 and "attachment" in d.headers["content-disposition"] and "Some <strong>text</strong>" in d.text
    web.patch(f"/api/pages/{p['id']}", json={"enabled": False}, headers=H)
    assert web.get("/api/pages").json()["pages"][0]["enabled"] is False
    assert web.delete(f"/api/pages/{p['id']}", headers=H).json()["pages"] == []
