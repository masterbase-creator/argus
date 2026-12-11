import os

import pytest


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Every test gets its own data dir and a file-based key, never your real keychain or ~/.argus."""
    data = tmp_path / "argusdata"
    monkeypatch.setenv("ARGUS_DATA_DIR", str(data))
    monkeypatch.setenv("ARGUS_KEY_BACKEND", "file")
    monkeypatch.setenv("ARGUS_CONFIG", str(tmp_path / "none.yaml"))
    from argus import skills
    from argus.config import load_config

    from argus import security

    skills._STORE = None
    security._REGISTERED.clear()
    cfg = load_config(model="test/model")
    skills.configure(cfg)
    yield cfg
    skills._STORE = None
