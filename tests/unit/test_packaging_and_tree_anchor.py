"""Tests for standalone packaging, runtime header bundling, and tree_anchor fallback."""

from __future__ import annotations

import builtins
import importlib
import sys
import tomllib
from pathlib import Path

import pytest

import alforce
from alforce.pipeline_utils import StepError
from alforce.steps.step6_transpile import _bundle_runtime

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_pyproject_uses_alforce_src_layout_and_bundles_runtime_headers():
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["name"] == "alf2c"
    assert data["project"]["dynamic"] == ["version"]
    assert data["tool"]["setuptools"]["dynamic"]["version"]["attr"] == "alforce.__version__"
    assert data["project"]["urls"]["Homepage"] == "https://github.com/LurkerPhD/ALForce"
    assert data["project"]["urls"]["Repository"] == "https://github.com/LurkerPhD/ALForce"
    assert data["project"]["scripts"]["alforce"] == "alforce.pipeline:cli_main"
    assert data["project"]["scripts"]["alf2c"] == "alforce.pipeline:cli_main"
    find_cfg = data["tool"]["setuptools"]["packages"]["find"]
    assert find_cfg["where"] == ["src"]
    assert find_cfg["include"] == ["alforce*"]
    assert data["tool"]["setuptools"]["package-data"]["alforce"] == ["runtime/*.h", "runtime/**/*.h"]


def test_release_workflow_configures_trusted_publishing():
    import yaml

    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
    jobs = wf["jobs"]
    assert {"build", "publish-testpypi", "publish-pypi"}.issubset(jobs)
    assert jobs["publish-testpypi"]["permissions"]["id-token"] == "write"
    assert jobs["publish-pypi"]["permissions"]["id-token"] == "write"


def test_package_contains_runtime_common_header():
    common_h = Path(alforce.__file__).resolve().parent / "runtime" / "common.h"
    assert common_h.is_file()


def test_bundle_runtime_raises_when_runtime_dir_missing(tmp_path, monkeypatch):
    fake_pkg = tmp_path / "alforce"
    fake_step = fake_pkg / "steps" / "step6_transpile.py"
    fake_step.parent.mkdir(parents=True)
    fake_step.write_text("", encoding="utf-8")

    import alforce.steps.step6_transpile as step6_mod

    monkeypatch.setattr(step6_mod, "__file__", str(fake_step))
    with pytest.raises(StepError, match="Runtime header directory not found"):
        _bundle_runtime(str(tmp_path / "out"))


def test_tree_anchor_standalone_fallback_without_alcorpora(monkeypatch):
    real_import = builtins.__import__

    def _block_alcorpora(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "alcorpora" or name.startswith("alcorpora."):
            raise ModuleNotFoundError("No module named 'alcorpora'")
        return real_import(name, globals, locals, fromlist, level)

    saved_mod = sys.modules.pop("alforce.tree_anchor", None)
    try:
        monkeypatch.setattr(builtins, "__import__", _block_alcorpora)
        mod = importlib.import_module("alforce.tree_anchor")
        assert mod.TREE == "${TREE}"
        assert mod.CORPUS == "${CORPUS}"
        assert mod.PLACEHOLDERS == ("${TREE}", "${CORPUS}")
        assert mod.expand_tree("${TREE}/lib/a.a", "/bld") == "/bld/lib/a.a"
        assert mod.expand_tree("${CORPUS}/src/x.f", "/bld", corpus="/corp") == "/corp/src/x.f"
        assert mod.expand_tree("/odd/$$dir", "/bld") == "/odd/$dir"
        with pytest.raises(mod.ProtocolError):
            mod.expand_tree("/bad/$var", "/bld")
        with pytest.raises(mod.ProtocolError):
            mod.expand_tree("${CORPUS}/src/x.f", "/bld")
    finally:
        sys.modules.pop("alforce.tree_anchor", None)
        if saved_mod is not None:
            sys.modules["alforce.tree_anchor"] = saved_mod
