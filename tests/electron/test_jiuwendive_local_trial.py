# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Verify the opt-in trial's planner configuration without desktop or network access."""

from __future__ import annotations

import os
from importlib.util import find_spec
from pathlib import Path

import pytest

HAS_RUNTIME = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_RUNTIME, reason="Requires the optional Open Skydive runtime"),
]

if HAS_RUNTIME:
    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker


@pytest.fixture
def shared_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for key in tuple(os.environ):
        if key.startswith(("OPENSKYDIVE_", "JIUWENDIVE_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "openskydive.toml").write_text("invalid workspace TOML", encoding="utf-8")
    path = tmp_path / ".config" / "openskydive" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text('provider = "ollama:shared"\nmax_turns = 41\n', encoding="utf-8")
    return path


def test_trial_skips_both_shared_and_workspace_config(
    shared_config: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared_config.write_text("invalid shared TOML", encoding="utf-8")
    monkeypatch.setenv("JIUWENDIVE_LOCAL_TRIAL", "1")
    monkeypatch.setenv("OPENSKYDIVE_PROVIDER", "openai-compatible:trial")
    monkeypatch.setenv("OPENSKYDIVE_MAX_TURNS", "12")
    monkeypatch.setenv("OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL", "http://127.0.0.1:12345/v1")
    config = worker.settings()
    assert config.provider == "openai-compatible:trial"
    assert config.base_url("openai-compatible") == "http://127.0.0.1:12345/v1"
    assert config.max_turns == 12
    assert config.decider == "local"
    assert shared_config.read_text(encoding="utf-8") == "invalid shared TOML"


@pytest.mark.parametrize("flag", [None, "0", "true"])
def test_regular_worker_still_honors_its_profile(
    shared_config: Path, monkeypatch: pytest.MonkeyPatch, flag: str | None,
) -> None:
    if flag is not None:
        monkeypatch.setenv("JIUWENDIVE_LOCAL_TRIAL", flag)
    config = worker.settings()
    assert config.provider == "ollama:shared"
    assert config.max_turns == 41


@pytest.mark.parametrize(
    "provider,decider,error",
    [
        ("", "local", "Missing planner"),
        ("fake:scripted", "local", "Unavailable planner"),
        ("missing-key-vendor:trial", "local", "Unavailable planner"),
        ("ollama:trial", "fake", "Unavailable decider"),
        ("ollama:trial", "structured:fake:scripted", "Unavailable decider"),
        ("ollama:trial", "missing-key-vendor:trial", "Unavailable decider"),
    ],
)
def test_trial_keeps_planner_and_decider_checks(
    shared_config: Path, monkeypatch: pytest.MonkeyPatch, provider: str, decider: str, error: str,
) -> None:
    monkeypatch.setenv("JIUWENDIVE_LOCAL_TRIAL", "1")
    if provider:
        monkeypatch.setenv("OPENSKYDIVE_PROVIDER", provider)
    monkeypatch.setenv("OPENSKYDIVE_DECIDER", decider)
    with pytest.raises(ValueError, match=error):
        worker.settings()
