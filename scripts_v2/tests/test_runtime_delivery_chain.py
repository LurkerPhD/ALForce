"""Tests for the R3 recursive runtime-header delivery chain and W1 config rules.

Verifies that adding or modifying a nested header under
``src/alforce/runtime/detail/foo.h`` invalidates:
  1. ``edd.runner._runtime_fp()``
  2. ``edd.runner._src_dependent_fingerprint()``
  3. ``edd.reconcile.ensure_current()`` (purging stale ``.o`` objects)
  4. setuptools ``package-data`` collection configured by ``pyproject.toml``

Also verifies ``configs/default_config.json`` keeps ``codereview.enabled``
``False`` and carries the 3 diff-scoped codereview veto rules.
"""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path
from types import SimpleNamespace

from setuptools.command.build_py import build_py
from setuptools.dist import Distribution

from edd import config as edd_config
from edd import reconcile, runner

REPO_ROOT = Path(__file__).resolve().parents[2]


def _setup_fake_runtime_repo(tmp_path: Path) -> tuple[Path, Path]:
    rt = tmp_path / "src" / "alforce" / "runtime"
    (rt / "detail").mkdir(parents=True)
    common = rt / "common.h"
    common.write_text("#pragma once\n// common\n", encoding="utf-8")
    nested = rt / "detail" / "foo.h"
    nested.write_text("#pragma once\n// v1\n", encoding="utf-8")
    py_file = tmp_path / "src" / "alforce" / "__init__.py"
    py_file.write_text('__version__ = "0.0.0"\n', encoding="utf-8")
    return rt, nested


def test_runtime_fp_invalidates_on_nested_runtime_header(tmp_path, monkeypatch):
    """Modifying src/alforce/runtime/detail/foo.h changes runner._runtime_fp()."""
    _rt, nested = _setup_fake_runtime_repo(tmp_path)
    monkeypatch.setattr(runner, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(runner, "_RUNTIME_FP", None)

    fp1 = runner._runtime_fp()
    nested.write_text("#pragma once\n// v2 changed\n", encoding="utf-8")
    monkeypatch.setattr(runner, "_RUNTIME_FP", None)
    fp2 = runner._runtime_fp()

    assert fp1 != fp2, "_runtime_fp() missed edit under src/alforce/runtime/detail/foo.h"


def test_src_dependent_fingerprint_invalidates_on_nested_runtime_header(tmp_path, monkeypatch):
    """Touching src/alforce/runtime/detail/foo.h invalidates _src_dependent_fingerprint()."""
    rt, nested = _setup_fake_runtime_repo(tmp_path)
    probe = tmp_path / "tests" / "runtime" / "probe.cpp"
    probe.parent.mkdir(parents=True)
    probe.write_text("int main() { return 0; }\n", encoding="utf-8")

    # Pin initial mtimes so nested header edit strictly advances newest mtime.
    base_ts = 1_700_000_000.0
    for p in (tmp_path / "src" / "alforce" / "__init__.py", rt / "common.h", nested):
        os.utime(p, (base_ts, base_ts))

    monkeypatch.setattr(runner, "PROJECT_ROOT", tmp_path)
    fp1 = runner._src_dependent_fingerprint(probe)

    newer_ts = base_ts + 120.0
    nested.write_text("#pragma once\n// bumped\n", encoding="utf-8")
    os.utime(nested, (newer_ts, newer_ts))

    fp2 = runner._src_dependent_fingerprint(probe)
    assert fp1 != fp2, "_src_dependent_fingerprint() missed nested runtime header mtime"


def test_reconcile_purges_objects_on_nested_runtime_header_edit(tmp_path, monkeypatch):
    """Newer src/alforce/runtime/detail/foo.h triggers reconcile .o purge."""
    rt, nested = _setup_fake_runtime_repo(tmp_path)
    cpp_candidates = tmp_path / "cpp_candidates"
    cpp_candidates.mkdir()
    done_sentinel = cpp_candidates / "_pipeline_done"
    done_sentinel.write_text("", encoding="utf-8")
    sample_cpp = cpp_candidates / "a.cpp"
    sample_cpp.write_text("void f() {}\n", encoding="utf-8")

    build_curr = tmp_path / "build_curr"
    obj_dir = build_curr / "CMakeFiles" / "app.dir"
    obj_dir.mkdir(parents=True)
    stale_obj = obj_dir / "a.cpp.o"
    stale_obj.write_bytes(b"ELF")

    # Initially: src/.py and runtime headers are OLDER than cpp_candidates.
    old_ts = 1_700_000_000.0
    cand_ts = 1_700_000_100.0
    for p in (tmp_path / "src" / "alforce" / "__init__.py", rt / "common.h", nested):
        os.utime(p, (old_ts, old_ts))
    for p in (done_sentinel, sample_cpp):
        os.utime(p, (cand_ts, cand_ts))

    monkeypatch.setattr(edd_config, "PROJECT_ROOT", tmp_path)
    ctx = SimpleNamespace(cpp_candidates=cpp_candidates, build_curr=build_curr)

    assert reconcile.ensure_current(ctx) is False
    assert stale_obj.exists()

    # Now edit ONLY the nested header so its mtime is newer than cpp_candidates.
    nested_ts = cand_ts + 60.0
    nested.write_text("#pragma once\n// v2\n", encoding="utf-8")
    os.utime(nested, (nested_ts, nested_ts))

    assert reconcile.ensure_current(ctx) is True
    assert not stale_obj.exists(), "reconcile.py did not purge .o for nested runtime/detail/foo.h"
    marker = cpp_candidates / "_runtime_rebuild_done"
    assert marker.exists()

    # Subsequent call with marker >= nested mtime must not re-purge.
    os.utime(marker, (nested_ts + 1.0, nested_ts + 1.0))
    assert reconcile.ensure_current(ctx) is False


def test_pyproject_package_data_collects_nested_runtime_headers(tmp_path):
    """pyproject.toml package-data globs collect both runtime/*.h and runtime/detail/*.h."""
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = data["tool"]["setuptools"]["package-data"]["alforce"]
    assert "runtime/*.h" in patterns
    assert "runtime/**/*.h" in patterns

    # Verify real setuptools build_py collects both top-level and nested headers.
    pkg_src = tmp_path / "src" / "alforce"
    (pkg_src / "runtime" / "detail").mkdir(parents=True)
    (pkg_src / "__init__.py").write_text('__version__ = "0.0.1"\n', encoding="utf-8")
    (pkg_src / "runtime" / "common.h").write_text("// top\n", encoding="utf-8")
    (pkg_src / "runtime" / "detail" / "foo.h").write_text("// nested\n", encoding="utf-8")

    old_cwd = Path.cwd()
    os.chdir(tmp_path)
    try:
        dist = Distribution({
            "name": "alf2c-test",
            "version": "0.0.1",
            "packages": ["alforce"],
            "package_dir": {"": "src"},
            "package_data": {"alforce": list(patterns)},
        })
        cmd = build_py(dist)
        cmd.ensure_finalized()
        collected: set[str] = set()
        for pkg, _src_dir, _build_dir, filenames in cmd.data_files:
            if pkg == "alforce":
                collected.update(Path(f).as_posix() for f in filenames)
    finally:
        os.chdir(old_cwd)

    assert "runtime/common.h" in collected
    assert "runtime/detail/foo.h" in collected


def test_default_config_codereview_disabled_and_has_diff_scoped_veto_rules():
    """default_config.json keeps codereview.enabled=False and carries all 3 W1 veto rules."""
    cfg = json.loads((REPO_ROOT / "configs" / "default_config.json").read_text(encoding="utf-8"))
    assert cfg["flow"]["tdd"]["codereview"]["enabled"] is False
    prompt = "\n".join(cfg["prompt"]["codereview"])
    assert "_call_slot" in prompt
    assert "UnitInfo" in prompt
    assert "check_runtime_abi_hygiene.py" in prompt


def test_precommit_uses_staged_snapshot_and_avoids_standalone_subheaders():
    """Pre-commit exports staged runtime snapshot, runs ABI hygiene + 8 combos +
    formal-entry probes, and never includes standalone io.h / fortran_string.h (E2)."""
    hook = (REPO_ROOT / ".githooks" / "pre-commit").read_text(encoding="utf-8")
    assert "git ls-files -z -- src/alforce/runtime | git checkout-index" in hook
    assert "check_runtime_abi_hygiene.py" in hook
    assert "-DF2C_MIXED_BUILD" in hook
    assert "test_unit_manager_lifecycle.cpp" in hook
    assert "test_char_scalar_traits.cpp" in hook
    assert '#include "runtime/io.h"' not in hook
    assert '#include "runtime/fortran_string.h"' not in hook


def test_ci_workflow_executes_runtime_probes_via_canonical_flow_and_runner():
    """CI checks 8-combo headers + ABI hygiene and executes all runtime probes
    on g++ and clang++ via scripts_v2/flow + scripts_v2.edd.runner."""
    import yaml

    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    jobs = wf["jobs"]
    assert "cpp-headers" in jobs
    assert "runtime-probes" in jobs

    hdr_steps = "\n".join(s.get("run", "") for s in jobs["cpp-headers"]["steps"])
    assert "check_runtime_abi_hygiene.py" in hdr_steps
    assert "-DF2C_MIXED_BUILD" in hdr_steps

    rp = jobs["runtime-probes"]
    assert set(rp["strategy"]["matrix"]["compiler"]) == {"g++", "clang++"}
    rp_steps = "\n".join(s.get("run", "") for s in rp["steps"])
    assert "scripts_v2.edd" in rp_steps and "runtime_test_file" in rp_steps
    assert "scripts_v2/flow" in rp_steps
    assert "ctest" in rp_steps
    assert "-O2" in rp_steps
