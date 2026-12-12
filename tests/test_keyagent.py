"""One keychain prompt per launch: the key agent shares the unlocked key only with this same program."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from argus import keyagent

pytestmark = pytest.mark.skipif(not keyagent.supported(), reason="needs Unix sockets with peer credentials")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def short_dir():
    d = Path(tempfile.mkdtemp(prefix="ak", dir="/tmp"))  # Unix socket paths must be short
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _fetch_from(python: str, d: Path, account: str) -> str:
    code = f"import sys; sys.path.insert(0, {str(ROOT)!r}); from pathlib import Path; from argus import keyagent; " \
           f"print(keyagent.fetch(Path({str(d)!r}), {account!r}))"
    return subprocess.run([python, "-c", code], capture_output=True, text=True, timeout=30).stdout.strip()


def test_same_program_gets_the_key_others_dont(short_dir):
    assert keyagent.serve(short_dir, "acct", "SECRET")
    sock = keyagent.sock_path(short_dir)
    assert (sock.stat().st_mode & 0o777) == 0o600 and (sock.parent.stat().st_mode & 0o777) == 0o700
    assert keyagent.fetch(short_dir, "acct") == "SECRET"
    assert keyagent.fetch(short_dir, "other") is None
    assert _fetch_from(sys.executable, short_dir, "acct") == "SECRET"
    other = shutil.which("python3", path="/usr/bin")
    if other and os.path.realpath(other) != os.path.realpath(sys.executable):
        assert _fetch_from(other, short_dir, "acct") in ("None", "")


def test_a_socket_others_can_open_is_not_trusted(short_dir):
    assert keyagent.serve(short_dir, "acct2", "SECRET2")
    sock = keyagent.sock_path(short_dir)
    os.chmod(sock, 0o666)
    try:
        assert keyagent.fetch(short_dir, "acct2") is None
    finally:
        os.chmod(sock, 0o600)


def test_store_can_move_the_key_to_a_protected_file(short_dir, monkeypatch):
    import keyring
    from keyring.backend import KeyringBackend

    from argus.store import Store

    class Mem(KeyringBackend):
        priority = 1
        data: dict = {}

        def get_password(self, s, u):
            return self.data.get((s, u))

        def set_password(self, s, u, p):
            self.data[(s, u)] = p

        def delete_password(self, s, u):
            self.data.pop((s, u), None)

    monkeypatch.delenv("ARGUS_KEY_BACKEND", raising=False)
    monkeypatch.setattr(keyagent, "fetch", lambda *a, **k: None)
    monkeypatch.setattr(keyagent, "serve", lambda *a, **k: False)
    before = keyring.get_keyring()
    keyring.set_keyring(Mem())
    try:
        _move(short_dir / "data", Mem, Store)
    finally:
        keyring.set_keyring(before)


def _move(data, Mem, Store):
    s = Store(str(data))
    assert s.key_backend == "keyring"
    s.put("x", {"a": 1})
    s.set_backend("file")
    assert (data / ".key").exists() and (data / ".key").stat().st_mode & 0o077 == 0 and not Mem.data
    s2 = Store(str(data))  # remembers the choice, never asks the keychain
    assert s2.key_backend == "file" and s2.get("x") == {"a": 1}
    s2.set_backend("keyring")
    assert not (data / ".key").exists() and Mem.data
    assert Store(str(data)).get("x") == {"a": 1}
    with pytest.raises(ValueError):
        s2.set_backend("cloud")


def test_the_key_moves_to_a_keychain_item_argus_owns(short_dir, monkeypatch):
    """macOS never prompts a program for items it created: the old item is read once, then copied into Argus's own."""
    import keyring
    from keyring.backend import KeyringBackend

    from argus.store import KEYRING_SERVICE, Store

    reads = []

    class Mem(KeyringBackend):
        priority = 1
        data: dict = {}

        def get_password(self, s, u):
            reads.append(u)
            return self.data.get((s, u))

        def set_password(self, s, u, p):
            self.data[(s, u)] = p

        def delete_password(self, s, u):
            self.data.pop((s, u), None)

    monkeypatch.delenv("ARGUS_KEY_BACKEND", raising=False)
    monkeypatch.setattr(keyagent, "fetch", lambda *a, **k: None)
    monkeypatch.setattr(keyagent, "serve", lambda *a, **k: False)
    before = keyring.get_keyring()
    keyring.set_keyring(Mem())
    try:
        data = short_dir / "data"
        s = Store(str(data))
        s.put("x", {"a": 1})
        old, own = s._account(), s._own_account()
        Mem.data[(KEYRING_SERVICE, old)] = Mem.data.pop((KEYRING_SERVICE, own))  # as an older Argus left it
        reads.clear()
        assert Store(str(data)).get("x") == {"a": 1} and reads == [own, old]  # the old item: read once
        reads.clear()
        assert Store(str(data)).get("x") == {"a": 1} and reads == [own]  # from now on only Argus's own item
        s.rotate_key()
        assert (KEYRING_SERVICE, old) not in Mem.data  # no stale copy of an old key is left behind
        assert Store(str(data)).get("x") == {"a": 1}
    finally:
        keyring.set_keyring(before)
