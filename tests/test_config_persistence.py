"""Regression tests for atomic config/state persistence in config.py."""

from __future__ import annotations

import os
from pathlib import Path

from omensense import config


def test_load_config_ignores_non_dict_json(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    cfg_path = config.config_file()
    cfg_path.write_text('["not", "a", "dict"]\n', encoding="utf-8")

    assert config.load_config() == {}
    assert config.save_user_profile("Alice - Engineer") is True
    assert config.load_user_profile()["user_name"] == "Alice"


def test_save_config_cleans_temp_file_on_serialization_error(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config.save_config({"ok": 1}) is True

    # Non-serializable object must fail cleanly without leaving .tmp files
    # or corrupting the existing config.json.
    assert config.save_config({"bad": object()}) is False
    assert config.load_config() == {"ok": 1}
    assert list(config.config_dir().glob("*.tmp")) == []


def test_save_state_cleans_temp_file_on_replace_error(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config.save_state({"version": 2, "active_profile": "balanced"}) is True

    def fail_replace(src, dst):
        raise OSError("simulated disk error")

    monkeypatch.setattr(os, "replace", fail_replace)
    assert config.save_state({"version": 2, "active_profile": "performance"}) is False
    assert config.load_state()["active_profile"] == "balanced"
    assert list(config.config_dir().glob("*.tmp")) == []
