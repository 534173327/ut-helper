"""Tests for config loading with forward/backward-compat unknown keys (BUG-003)."""

from __future__ import annotations

from pathlib import Path

import tomli_w

import ut_helper.config as cfg_mod
from ut_helper.config import AppConfig


def test_from_dict_ignores_unknown_keys():
    """BUG-003: Unknown keys in the config file must be ignored, not crash."""
    data = {
        "llm": {
            "provider": "openai",
            "model": "gpt-4o-mini",
            "api_key": "sk-xxx",
            "base_url": "https://api.openai.com/v1",
            "future_field": "ignore me",  # forward-compat
        },
        "github": {"token": "", "future_pat_kind": "fine-grained"},
        "ui": {"language": "zh", "output_dir": "./out", "theme": "dark"},
        "telemetry": {"enabled": False},  # whole unknown section
    }
    cfg = AppConfig.from_dict(data)
    assert cfg.llm.provider == "openai"
    assert cfg.llm.api_key == "sk-xxx"
    assert cfg.github.token == ""
    assert cfg.ui.language == "zh"


def test_from_dict_missing_sections_uses_defaults():
    cfg = AppConfig.from_dict({})
    assert cfg.llm.provider == "openai"
    assert cfg.ui.language == "auto"


def test_load_config_round_trip_with_unknowns(tmp_path: Path, monkeypatch):
    """End-to-end: write a TOML with extra keys, make sure load_config survives."""
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(cfg_mod, "CONFIG_DIR", fake_home / ".ut-helper")
    monkeypatch.setattr(cfg_mod, "CONFIG_PATH", fake_home / ".ut-helper" / "config.toml")
    monkeypatch.setattr(cfg_mod, "MEMORY_DIR", fake_home / ".ut-helper" / "memory")

    cfg_mod.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(cfg_mod.CONFIG_PATH, "wb") as f:
        tomli_w.dump(
            {
                "llm": {"provider": "openai", "api_key": "k", "model": "m", "base_url": "u", "x": 1},
                "github": {"token": "t"},
                "ui": {"language": "en", "output_dir": "./o", "y": 2},
                "extra": {"z": 3},
            },
            f,
        )

    cfg = cfg_mod.load_config()
    assert cfg.llm.api_key == "k"
    assert cfg.ui.language == "en"
