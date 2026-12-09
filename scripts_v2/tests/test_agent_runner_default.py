"""Tests for the default agent profile and the missing-config fallback."""

from __future__ import annotations

import sys
from pathlib import Path

_UTIL = Path(__file__).resolve().parents[1] / "util"
if str(_UTIL) not in sys.path:
    sys.path.insert(0, str(_UTIL))

from agent_runner import list_agent_names, load_agent_config  # noqa: E402


def test_default_agent_is_the_first_configured_profile() -> None:
    """The default is whatever leads config.json's agent array (now claude)."""
    profile = load_agent_config()
    assert profile["name"] == "claude"
    assert profile["args"][0] == "claude"
    assert list_agent_names()[0] == "claude"


def test_missing_config_falls_back_to_agy(tmp_path: Path) -> None:
    missing = str(tmp_path / "nonexistent.json")
    profile = load_agent_config(config_path=missing)
    assert profile["name"] == "agy"
    assert profile["args"][0] == "agy"
    assert list_agent_names(config_path=missing) == ["agy"]
