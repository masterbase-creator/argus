"""Notifications carry Argus's name and icon, and the text is never spliced into a script."""
from pathlib import Path

from argus import notify


class Popen:
    calls: list = []

    def __init__(self, args, **kw):
        Popen.calls.append((args, kw))


def _setup(monkeypatch, platform):
    Popen.calls = []
    monkeypatch.setattr(notify.sys, "platform", platform)
    monkeypatch.setattr(notify.subprocess, "Popen", Popen)


def test_mac_outside_the_app_asks_the_installed_app_to_post_it(monkeypatch, tmp_path):
    _setup(monkeypatch, "darwin")
    exe = tmp_path / "Argus"
    monkeypatch.setattr(notify, "_in_app_bundle", lambda: False)
    monkeypatch.setattr(notify, "_installed_app", lambda: exe)
    assert notify.send('Done"; do shell script "rm -rf ~"', "Argus")
    args, kw = Popen.calls[0]
    assert args == [str(exe), notify.NOTIFY_FLAG, "Argus", 'Done"; do shell script "rm -rf ~"']


def test_mac_last_resort_passes_text_as_arguments(monkeypatch):
    _setup(monkeypatch, "darwin")
    monkeypatch.setattr(notify, "_in_app_bundle", lambda: False)
    monkeypatch.setattr(notify, "_installed_app", lambda: None)
    notify.send('x" & (do shell script "id")')
    args = Popen.calls[0][0]
    assert args[0] == "osascript" and args[-1] == 'x" & (do shell script "id")'
    assert all('do shell script' not in a for a in args[:-1])


def test_mac_inside_the_app_posts_natively(monkeypatch):
    _setup(monkeypatch, "darwin")
    seen = []
    monkeypatch.setattr(notify, "_in_app_bundle", lambda: True)
    monkeypatch.setattr(notify, "post_native", lambda t, m, wait=0: seen.append((t, m)) or True)
    assert notify.send("Goal done", "Argus") and seen == [("Argus", "Goal done")] and not Popen.calls


def test_linux_uses_the_argus_icon(monkeypatch):
    _setup(monkeypatch, "linux")
    monkeypatch.setattr(notify.shutil, "which", lambda n: "/usr/bin/notify-send")
    notify.send("hello")
    args = Popen.calls[0][0]
    assert args[:5] == ["notify-send", "-a", "Argus", "-i", str(notify.ICON)] and Path(args[4]).exists()


def test_windows_needs_the_installer_shortcut_and_passes_text_by_environment(monkeypatch):
    _setup(monkeypatch, "win32")
    monkeypatch.setattr(notify, "_windows_installed", lambda: False)
    assert not notify.send("hi") and not Popen.calls
    monkeypatch.setattr(notify, "_windows_installed", lambda: True)
    assert notify.send("$(Remove-Item C:\\)", "Argus")
    args, kw = Popen.calls[0]
    assert "$(Remove-Item" not in " ".join(args) and kw["env"]["ARGUS_N_BODY"] == "$(Remove-Item C:\\)"
    assert kw["env"]["ARGUS_N_APP"] == "Argus.Desktop"
