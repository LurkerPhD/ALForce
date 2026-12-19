"""Tests for the default agent profile and the missing-config fallback."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_SCRIPTS_V2 = Path(__file__).resolve().parents[1]
_UTIL = _SCRIPTS_V2 / "util"
for _p in (str(_SCRIPTS_V2), str(_UTIL)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from agent_runner import list_agent_names, load_agent_config  # noqa: E402
from edd.config import root_config_path  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_CONFIG = _REPO_ROOT / "configs" / "default_config.json"


def test_default_agent_is_the_first_configured_profile() -> None:
    """The default in configs/default_config.json is claude."""
    cfg = str(_DEFAULT_CONFIG)
    profile = load_agent_config(config_path=cfg)
    assert profile["name"] == "claude"
    assert profile["args"][0] == "claude"
    assert list_agent_names(config_path=cfg)[0] == "claude"


def test_config_override_priority_root_then_configs_then_default(tmp_path: Path) -> None:
    """Priority order is <root>/config.json > <root>/configs/config.json > <root>/configs/default_config.json."""
    cfg_dir = tmp_path / "configs"
    cfg_dir.mkdir(parents=True)
    default_cfg = cfg_dir / "default_config.json"
    default_cfg.write_text('{"agent": [{"name": "claude", "args": ["claude"]}]}', encoding="utf-8")

    assert root_config_path(tmp_path) == default_cfg
    assert load_agent_config(repo_root=tmp_path)["name"] == "claude"
    assert list_agent_names(repo_root=tmp_path) == ["claude"]

    local_cfg = cfg_dir / "config.json"
    local_cfg.write_text('{"agent": [{"name": "agy", "args": ["agy"]}]}', encoding="utf-8")
    assert root_config_path(tmp_path) == local_cfg
    assert load_agent_config(repo_root=tmp_path)["name"] == "agy"
    assert list_agent_names(repo_root=tmp_path) == ["agy"]

    top_cfg = tmp_path / "config.json"
    top_cfg.write_text('{"agent": [{"name": "codex", "args": ["codex"]}]}', encoding="utf-8")
    assert root_config_path(tmp_path) == top_cfg
    assert load_agent_config(repo_root=tmp_path)["name"] == "codex"
    assert list_agent_names(repo_root=tmp_path) == ["codex"]


def test_missing_or_invalid_config_raises_runtime_error(tmp_path: Path) -> None:
    missing = str(tmp_path / "nonexistent.json")
    with pytest.raises(RuntimeError):
        load_agent_config(config_path=missing)
    with pytest.raises(RuntimeError):
        list_agent_names(config_path=missing)

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(RuntimeError):
        load_agent_config(config_path=str(bad_json))

    empty = tmp_path / "empty.json"
    empty.write_text('{"agent": []}', encoding="utf-8")
    with pytest.raises(RuntimeError):
        load_agent_config(config_path=str(empty))
    with pytest.raises(RuntimeError):
        list_agent_names(config_path=str(empty))
