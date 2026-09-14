"""The conversion must run with the same code-generation flags the
reference build used.

R28-9.  -finit-local-zero changes whether a local array declaration
initializes storage, so a corpus built with it must be CONVERTED with it
-- exactly as -fno-automatic already is.  A project declares its
reference flags once (``build_script`` → ``_get_flags``); the harness that
drives the conversion must derive the pipeline's flags from that same
authority instead of hard-coding its own list.  Hard-coded lists already
drifted: only NASTRAN's reference build passes -finit-local-zero, yet
naively adding it everywhere would make the other two corpora (whose
reference gfortran zeroes nothing) diverge from their references.

Pinned:
  1. -finit-local-zero is a per-project property read from the project's
     own reference flags;
  2. conversion derives it from that authority, not from a local list;
  3. a project whose reference flags omit the option does not get it.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

PROJECT_CONFIGS = sorted(ROOT.glob("f2c_*.json"))


def _load_build_module(json_path: Path):
    """Import the module a project config names as its reference builder."""
    import json
    cfg = json.loads(json_path.read_text())
    rel = cfg["build_script"]
    path = ROOT / rel
    assert path.exists(), f"{json_path.name}: build_script {rel} not found"
    spec = importlib.util.spec_from_file_location(
        f"_projcfg_{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("cfg", PROJECT_CONFIGS, ids=lambda p: p.stem)
def test_project_declares_its_codegen_conversion_flags(cfg: Path):
    """Every project exposes the codegen flags of its reference build."""
    mod = _load_build_module(cfg)
    assert hasattr(mod, "codegen_conversion_flags"), (
        f"{cfg.name}: {mod.__name__} does not derive the conversion's "
        "code-generation flags from its own reference flags — a second "
        "hand-written list is exactly how the two drift apart")
    flags = mod.codegen_conversion_flags()
    assert isinstance(flags, list) and all(isinstance(f, str) for f in flags)


def test_nastran_reference_needs_finit_local_zero():
    """The one project that builds its reference with the flag must
    convert with it; -fno-automatic is the precedent for the mapping."""
    mod = _load_build_module(ROOT / "f2c_nastran95.json")
    flags = mod.codegen_conversion_flags()
    assert "--finit-local-zero" in flags and "--fno-automatic" in flags


def test_projects_without_the_flag_do_not_get_it():
    """MYSTRAN and LAPACK references do not pass -finit-local-zero, so
    their conversion must not either — their locals are uninitialized in
    the reference and zeroing them would diverge from it."""
    for name in ("f2c_mystran.json", "f2c_lapack.json"):
        mod = _load_build_module(ROOT / name)
        flags = mod.codegen_conversion_flags()
        assert "--finit-local-zero" not in flags, (
            f"{name}: conversion would zero-init locals, but this corpus's "
            "reference gfortran build does not")
        assert "--fno-automatic" in flags
