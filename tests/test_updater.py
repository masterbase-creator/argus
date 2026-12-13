"""The desktop app's updater: version checks, verified downloads, and who may install."""
import hashlib
import io
import json

import pytest

from argus import updater

BLOB = b"pretend this is Argus" * 1000
NAME = "Argus-macOS-AppleSilicon.dmg"


class _Resp(io.BytesIO):
    def __init__(self, data: bytes):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_github(monkeypatch, version="9.9.0", blob=BLOB, sums=None, assets=True):
    base = "https://github.com/masterbase-creator/argus/releases/download/v" + version + "/"
    rel = {"tag_name": "v" + version, "body": "## New\n- things", "html_url": "https://github.com/x/releases/v" + version,
           "published_at": "2026-12-20T00:00:00Z", "draft": False, "prerelease": False,
           "assets": [{"name": NAME, "browser_download_url": base + NAME},
                      {"name": "SHA256SUMS.txt", "browser_download_url": base + "SHA256SUMS.txt"},
                      {"name": "evil.dmg", "browser_download_url": "https://evil.example/evil.dmg"}] if assets else []}
    sums = sums if sums is not None else f"{hashlib.sha256(blob).hexdigest()}  {NAME}\n"
    calls = []

    def get(url, timeout=20):
        calls.append(url)
        if url == updater.API:
            return _Resp(json.dumps(rel).encode())
        if url.endswith("SHA256SUMS.txt"):
            return _Resp(sums.encode())
        if url.endswith(NAME):
            return _Resp(blob)
        raise AssertionError(url)

    monkeypatch.setattr(updater, "_get", get)
    monkeypatch.setattr(updater, "asset_name", lambda: NAME)
    monkeypatch.setattr(updater, "cannot_install", lambda: "")
    return calls


def test_versions():
    assert updater.newer("0.5.0", "0.4.1") and updater.newer("v0.10.0", "0.9.9")
    assert not updater.newer("0.4.1", "0.4.1") and not updater.newer("0.4.0", "0.4.1")
    assert updater.newer("0.5.0", "0.5.0rc1") and not updater.newer("0.5.0rc1", "0.5.0")
    assert updater.parse_version("garbage") == (0, 0, 0, 0)


def test_check_finds_release_and_ignores_foreign_assets(monkeypatch):
    calls = _fake_github(monkeypatch)
    s = updater.check(force=True)
    assert s["available"] and s["latest"] == "9.9.0" and "things" in s["notes"]
    assert "evil.dmg" not in updater.state()["assets"]
    updater.check()  # within 12 hours: no second request
    assert calls.count(updater.API) == 1


def test_check_offline_never_raises(monkeypatch):
    def boom(url, timeout=20):
        raise OSError("offline")

    monkeypatch.setattr(updater, "_get", boom)
    s = updater.check(force=True)
    assert not s["available"] and "offline" in s["check_error"]


def test_download_verifies_checksum(monkeypatch):
    _fake_github(monkeypatch)
    updater.check(force=True)
    path = updater.download()
    assert path.read_bytes() == BLOB and updater.status()["ready"]


def test_tampered_download_is_refused(monkeypatch):
    _fake_github(monkeypatch, sums="0" * 64 + f"  {NAME}\n")
    updater.check(force=True)
    with pytest.raises(ValueError, match="checksum"):
        updater.download()
    assert not updater.status()["ready"]
    assert not any(p.name.startswith("Argus") for p in updater._updates_dir().iterdir())


def test_no_checksum_file_no_install(monkeypatch):
    _fake_github(monkeypatch, sums=f"{'a' * 64}  other-file\n")
    updater.check(force=True)
    with pytest.raises(ValueError, match="isn't listed"):
        updater.download()


def test_install_refuses_file_changed_after_verification(monkeypatch):
    _fake_github(monkeypatch)
    updater.check(force=True)
    path = updater.download()
    path.write_bytes(b"swapped")
    with pytest.raises(ValueError, match="changed on disk"):
        updater.install()


def test_up_to_date_downloads_nothing(monkeypatch):
    _fake_github(monkeypatch, version="0.0.1")
    updater.check(force=True)
    assert not updater.status()["available"]
    with pytest.raises(ValueError, match="up to date"):
        updater.download()


def test_modes_skip_and_just_updated():
    assert updater.mode() == "ask"
    assert updater.set_mode("auto")["mode"] == "auto"
    with pytest.raises(ValueError):
        updater.set_mode("sometimes")
    updater._save(installing=updater.__version__, installed_from="0.0.1")
    assert updater.status()["just_updated"]
    assert not updater.seen_update()["just_updated"]


def test_source_installs_cannot_self_update():
    assert updater.install_kind() == "source"  # the tests run from a checkout
    assert "git pull" in updater.cannot_install()


def test_mac_helper_restores_on_failure(tmp_path, monkeypatch):
    cmd = updater._helper_mac(tmp_path / "new.app", tmp_path / "My Apps" / "Argus.app", relaunch=True)
    text = open(cmd[-1]).read()
    assert "'" + str(tmp_path / "My Apps" / "Argus.app") + "'" in text  # quoted: spaces are safe
    assert 'mv "$old" "$app"' in text and 'open "$app"' in text and "kickstart" in text


def test_api(isolated, monkeypatch):
    from fastapi.testclient import TestClient

    from argus import skills
    from argus.webapp import server
    from test_webapp import H, ORIGIN, login

    _fake_github(monkeypatch)
    server.STATE["hosts"] = {"testserver"}
    server.STATE["origins"] = {ORIGIN}
    server.LOGIN_FAILS.clear()
    c = TestClient(server.app, follow_redirects=False, client=("127.0.0.1", 50000))
    c.password = skills.store().secret("web_password")
    login(c)
    d = c.post("/api/update/check", headers=H).json()
    assert d["available"] and d["latest"] == "9.9.0"
    assert c.patch("/api/update", json={"mode": "off"}, headers=H).json()["mode"] == "off"
    assert c.patch("/api/update", json={"skip": "9.9.0"}, headers=H).json()["skipped"]
    server.STATE["desktop"] = False
    assert c.post("/api/update/install", headers=H).status_code == 400  # only the desktop app installs
    remote = TestClient(server.app, follow_redirects=False, client=("203.0.113.5", 50000))
    remote.password = c.password
    login(remote)
    assert remote.post("/api/update/install", headers=H).status_code == 403
