import io
import sys

from argus import runtime


def test_console_prints_emoji_even_on_a_cp1252_console(monkeypatch):
    buf = io.BytesIO()
    out = io.TextIOWrapper(buf, encoding="cp1252")  # what a Windows console gives a frozen app
    monkeypatch.setattr(sys, "stdout", out)
    runtime.utf8_console()
    print("\U0001f441 Argus is running")
    sys.stdout.flush()
    assert "\U0001f441".encode() in buf.getvalue()
