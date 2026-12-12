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
    from argus import router

    monkeypatch.setattr(router, "_available", lambda: [])  # no real Claude/Ollama checks: just the configured model
    from argus import team

    monkeypatch.setattr(team, "kick", lambda: None)  # never start a real `argus team drain` (it would run real brains)
    from argus import briefing

    monkeypatch.setattr(briefing, "DEFAULTS", {**briefing.DEFAULTS, "notify": False})  # no desktop notifications in tests
    cfg = load_config(model="test/model")
    skills.configure(cfg)
    yield cfg
    skills._STORE = None
