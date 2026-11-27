"""External/native module discovery in Path A must stay bounded and never walk system roots.

In Path A, ``FortranASTToHIRPass._discover_external_module_programs`` avoids
unbounded filesystem walks by:
1. Exiting immediately when all USEd modules are locally defined or intrinsic.
2. Pruning hidden directories, ``build*``, and ``_SKIP_DIRS`` (``build``,
   ``.git``, ``CMakeFiles``, ``__pycache__``, ``.venv``, ``modules``, ``ref``, ``cpp``).
3. Refusing to climb into ``/``, ``tempfile.gettempdir()``, ``~``, test-root
   basenames, or any parent directory containing ``.git`` for tier-2 sibling lookup.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

from src.hir.source_program_builder import source_program_from_data
from src.passes.ast_to_hir import FortranASTToHIRPass
from src.passes.infrastructure import PassContext
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _decode_unit(path: Path) -> tuple[object, dict[object, str]]:
    pre = _build_preproc_file_record(
        {"id": path.stem, "path": str(path), "flags": {}},
        [str(path.parent)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    prog = source_program_from_data(parsed["source_program"])
    paths = {sf.file_id: str(path) for sf in prog.files}
    return prog, paths


def test_tier2_refuses_to_walk_system_tmp_root() -> None:
    """A scratch directory directly under ``/tmp`` must NOT walk sibling ``/tmp`` trees."""
    with tempfile.TemporaryDirectory() as scratch_dir, tempfile.TemporaryDirectory() as sibling_dir:
        scratch = Path(scratch_dir)
        sibling = Path(sibling_dir)
        assert os.path.abspath(str(scratch.parent)) == os.path.abspath(tempfile.gettempdir())

        (sibling / "sib_mod.f90").write_text(
            "module sib_mod\n  integer :: v = 1\nend module sib_mod\n",
            encoding="utf-8",
        )
        caller = scratch / "caller.f90"
        caller.write_text(
            "program p\n  use sib_mod\nend program p\n",
            encoding="utf-8",
        )
        prog, fpaths = _decode_unit(caller)
        ext_progs, _ext_paths, _ext_fids = FortranASTToHIRPass()._discover_external_module_programs(
            [prog], fpaths, PassContext(),
        )
        assert ext_progs == [], "tier-2 discovery must never walk tempfile.gettempdir()"


def test_tier2_stops_at_git_root_and_skip_dirs(tmp_path: Path) -> None:
    """Discovery stops climbing at ``.git`` roots and prunes ``build`` / hidden directories."""
    (tmp_path / ".git").mkdir()
    work = tmp_path / "work"
    sib = tmp_path / "sibling"
    work.mkdir()
    sib.mkdir()
    (sib / "sib_mod.f90").write_text(
        "module sib_mod\n  integer :: x = 1\nend module sib_mod\n",
        encoding="utf-8",
    )
    (work / "build").mkdir()
    (work / "build" / "built_mod.f90").write_text(
        "module built_mod\n  integer :: y = 2\nend module built_mod\n",
        encoding="utf-8",
    )
    (work / ".hidden").mkdir()
    (work / ".hidden" / "hid_mod.f90").write_text(
        "module hid_mod\n  integer :: z = 3\nend module hid_mod\n",
        encoding="utf-8",
    )
    caller = work / "caller.f90"
    caller.write_text(
        "program p\n  use sib_mod\n  use built_mod\n  use hid_mod\nend program p\n",
        encoding="utf-8",
    )
    prog, fpaths = _decode_unit(caller)
    ext_progs, _ext_paths, _ext_fids = FortranASTToHIRPass()._discover_external_module_programs(
        [prog], fpaths, PassContext(),
    )
    assert ext_progs == []


def test_early_exit_when_all_uses_are_local_or_intrinsic(tmp_path: Path, monkeypatch) -> None:
    """When no external module is unresolved, ``os.walk`` is never called."""
    work = tmp_path / "proj"
    work.mkdir()
    caller = work / "local.f90"
    caller.write_text(
        "module m_loc\n  integer :: k = 1\nend module m_loc\n"
        "program p\n  use iso_fortran_env, only: int32\n  use m_loc\nend program p\n",
        encoding="utf-8",
    )
    prog, fpaths = _decode_unit(caller)

    def _forbid_walk(*_a, **_k):
        raise AssertionError("os.walk must not run when all modules are local/intrinsic")

    monkeypatch.setattr(os, "walk", _forbid_walk)
    ext_progs, ext_paths, ext_fids = FortranASTToHIRPass()._discover_external_module_programs(
        [prog], fpaths, PassContext(),
    )
    assert ext_progs == [] and ext_paths == {} and ext_fids == set()


def test_small_project_sibling_module_is_discovered(tmp_path: Path) -> None:
    """An ordinary project tree (non-root, non-.git parent) discovers its sibling module."""
    proj = tmp_path / "proj"
    sub = proj / "src"
    sib = proj / "mods"
    sub.mkdir(parents=True)
    sib.mkdir(parents=True)
    mod_file = sib / "m_ext.f90"
    mod_file.write_text(
        "module m_ext\n  integer :: payload = 42\nend module m_ext\n",
        encoding="utf-8",
    )
    caller = sub / "caller.f90"
    caller.write_text(
        "program p\n  use m_ext\n  print *, payload\nend program p\n",
        encoding="utf-8",
    )
    prog, fpaths = _decode_unit(caller)
    ext_progs, ext_paths, _ext_fids = FortranASTToHIRPass()._discover_external_module_programs(
        [prog], fpaths, PassContext(),
    )
    assert len(ext_progs) == 1
    assert set(ext_paths.values()) == {str(mod_file)}
