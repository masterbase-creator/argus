"""Encrypted-at-rest personal data store.

Everything personal (memories, profile, preferences, knowledge base, sessions, audit log, API token) is
encrypted with Fernet (AES-128-CBC + HMAC-SHA256, from the `cryptography` library). The key lives in the
OS keychain via `keyring` (macOS Keychain, Windows Credential Locker, Secret Service on Linux). If no
keychain exists, a 0600 key file is used and `argus doctor` warns about it.
"""

from __future__ import annotations

import copy
import json
import os
import secrets
import stat
import tempfile
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from . import runtime

KEYRING_SERVICE = "argus-assistant"


class Store:
    def __init__(self, data_dir: str, key_backend: str | None = None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.data_dir, 0o700)
        self.key_backend = key_backend or os.environ.get("ARGUS_KEY_BACKEND") or self._chosen_backend() or "keyring"
        self._fernet = MultiFernet([Fernet(k) for k in self._load_keys()])
        self._migrate_plaintext()

    # ------------------------------------------------------------------ keys
    def _account(self) -> str:
        """The keychain item older versions used (created by whatever program first ran Argus)."""
        return f"data-key:{self.data_dir.resolve()}"

    def _own_account(self) -> str:
        """The keychain item this program creates itself. macOS never asks a program for the items it created, so
        once the key lives here Argus opens without a password prompt (until an update changes the app's identity)."""
        return f"argus-key:{self.data_dir.resolve()}"

    def _keyring_get(self) -> str | None:
        import keyring

        raw = keyring.get_password(KEYRING_SERVICE, self._own_account())
        if raw:
            return raw
        raw = keyring.get_password(KEYRING_SERVICE, self._account())  # the old item: macOS asks once
        if raw:
            keyring.set_password(KEYRING_SERVICE, self._own_account(), raw)  # ours from now on: no more prompts
        return raw

    def _keyring_set(self, raw: str) -> None:
        import keyring

        keyring.set_password(KEYRING_SERVICE, self._own_account(), raw)

    def _keyring_forget(self, old_too: bool = True) -> None:
        import keyring

        for acct in (self._own_account(), self._account()) if old_too else (self._account(),):
            try:
                keyring.delete_password(KEYRING_SERVICE, acct)
            except Exception:
                pass

    def _key_file(self) -> Path:
        return self.data_dir / ".key"

    def _backend_marker(self) -> Path:
        return self.data_dir / ".key_backend"

    def _chosen_backend(self) -> str | None:
        """Where you chose to keep the key (Settings > Security): "keyring" or "file"."""
        try:
            v = self._backend_marker().read_text().strip()
            return v if v in ("keyring", "file") else None
        except OSError:
            return None

    def set_backend(self, backend: str) -> str:
        """Move the data key between the OS keychain and a protected 0600 file. Your data is not re-encrypted."""
        if backend not in ("keyring", "file"):
            raise ValueError("backend must be keyring or file")
        if backend == self.key_backend:
            return backend
        raw = ",".join(k.decode() for k in self._load_keys())
        if backend == "file":
            self._write_private(self._key_file(), raw.encode())
            self._keyring_forget()
        else:
            self._keyring_set(raw)
            try:
                self._key_file().unlink()
            except OSError:
                pass
        self._write_private(self._backend_marker(), backend.encode())
        self.key_backend = backend
        return backend

    def _load_keys(self) -> list[bytes]:
        raw = None
        if self.key_backend == "keyring":
            from . import keyagent

            raw = keyagent.fetch(self.data_dir, self._account())  # another Argus process already unlocked it
            if not raw:
                try:
                    raw = self._keyring_get()
                    if not raw:
                        raw = Fernet.generate_key().decode()
                        self._keyring_set(raw)
                except Exception:
                    self.key_backend = "file"
            if raw and self.key_backend == "keyring":
                keyagent.serve(self.data_dir, self._account(), raw)  # so this program's other processes don't ask
        if self.key_backend == "file":
            kf = self._key_file()
            if kf.exists():
                raw = kf.read_text().strip()
            else:
                raw = Fernet.generate_key().decode()
                self._write_private(kf, raw.encode())
        return [k.encode() for k in raw.split(",")]

    def _save_keys(self, keys: list[bytes]) -> None:
        raw = ",".join(k.decode() for k in keys)
        if self.key_backend == "keyring":
            self._keyring_set(raw)
            self._keyring_forget(old_too=False)  # the old item would now hold an outdated key
            from . import keyagent

            keyagent.serve(self.data_dir, self._account(), raw)
        else:
            self._write_private(self._key_file(), raw.encode())

    def rotate_key(self) -> int:
        """Generate a new key and re-encrypt every file with it. Returns number of files rewritten."""
        new = Fernet.generate_key()
        old_keys = self._load_keys()
        self._save_keys([new, *old_keys])
        self._fernet = MultiFernet([Fernet(new), *[Fernet(k) for k in old_keys]])
        n = 0
        for f in self.data_dir.glob("*.enc"):
            self._write_private(f, self._fernet.rotate(f.read_bytes()))
            n += 1
        audit = self.data_dir / "audit.log"
        if audit.exists():
            lines = [self._fernet.rotate(l.encode()).decode() for l in audit.read_text().splitlines() if l.strip()]
            self._write_private(audit, ("\n".join(lines) + "\n").encode())
            n += 1
        self._save_keys([new])
        self._fernet = MultiFernet([Fernet(new)])
        return n

    # ------------------------------------------------------------------ crypto
    def encrypt(self, data: bytes) -> bytes:
        return self._fernet.encrypt(data)

    def decrypt(self, token: bytes) -> bytes:
        try:
            return self._fernet.decrypt(token)
        except InvalidToken as e:
            raise ValueError("cannot decrypt: data was tampered with or the key is wrong") from e

    # ------------------------------------------------------------------ files
    @staticmethod
    def _write_private(path: Path, data: bytes) -> None:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")  # mkstemp makes it 0600 already
        try:
            with os.fdopen(fd, "wb") as f:  # closed before any rename or cleanup: Windows can't move an open file
                if os.name != "nt":
                    os.fchmod(f.fileno(), 0o600)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            for attempt in range(20):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:  # Windows: another process is reading the old file for a moment
                    if os.name != "nt" or attempt == 19:
                        raise
                    time.sleep(0.05)
        except BaseException:
            try:
                Path(tmp).unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def get(self, name: str, default=None):
        p = self.data_dir / f"{name}.enc"
        if not p.exists():
            return default
        return json.loads(self.decrypt(p.read_bytes()))

    def put(self, name: str, obj) -> None:
        self._write_private(self.data_dir / f"{name}.enc", self.encrypt(json.dumps(obj, default=str).encode()))

    def update(self, name: str, fn, default=None):
        """Locked read-modify-write: `fn(obj)` edits obj in place and its return value is passed back.

        The web app and the team daemon are separate processes sharing this store, so every shared record
        (outbox, CRM, task queue, run log) is changed only under an exclusive file lock.
        """
        fd = os.open(self.data_dir / f".{name}.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            runtime.lock(fd)
            obj = self.get(name, copy.deepcopy(default))
            result = fn(obj)
            self.put(name, obj)
            return result
        finally:
            runtime.unlock(fd)
            os.close(fd)

    def secret(self, name: str) -> str:
        """Get-or-create a random secret (API token, web password) stored encrypted."""
        secrets_map = self.get("secrets", {})
        if name not in secrets_map:
            secrets_map[name] = secrets.token_urlsafe(32)
            self.put("secrets", secrets_map)
        return secrets_map[name]

    def _migrate_plaintext(self) -> None:
        legacy = self.data_dir / "memory.json"
        if legacy.exists() and not (self.data_dir / "memory.enc").exists():
            try:
                self.put("memory", json.loads(legacy.read_text() or "[]"))
            except Exception:
                return
        if legacy.exists():
            size = legacy.stat().st_size
            with legacy.open("r+b") as f:  # overwrite before unlinking
                f.write(b"\0" * size)
            legacy.unlink()
        hist = self.data_dir / "history.txt"
        if hist.exists():
            hist.unlink()

    def insecure_files(self) -> list[str]:
        bad = []
        for f in self.data_dir.iterdir():
            if f.is_file() and stat.S_IMODE(f.stat().st_mode) & 0o077:
                bad.append(str(f))
        return bad
