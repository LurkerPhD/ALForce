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


def _parse_unit(path: Path) -> dict:
    pre = _build_preproc_file_record(
        {"id": path.stem, "path": str(path), "flags": {}},
        [str(path.parent)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    return parsed


def _decode_unit(path: Path) -> tuple[object, dict[object, str]]:
    parsed = _parse_unit(path)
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


def test_native_module_pass_rejects_success_record_without_authoritative_source():
    ctx = PassContext()
    payload = {
        "files": [
            {"status": "failed", "source_path": "bad.f90"},
            {"status": "ok", "source_path": "missing.f90", "id": "missing"},
        ],
    }

    result = FortranASTToHIRPass().run(ctx, payload)

    assert not result.ok
    assert result.output is payload
    error, = result.diagnostics.errors()
    assert error.code == "E013"
    assert error.message == "missing.f90: parser output is missing required SourceProgram payload"
    assert ctx.source_program is None
    assert ctx.source_programs == []
    assert ctx.external_module_file_ids == frozenset()
    assert ctx.source_flag_ids_by_path == {"missing.f90": "missing"}


def test_native_module_pass_keeps_discovering_after_unavailable_files(tmp_path, monkeypatch):
    from src.steps import step3_parse

    root = tmp_path / "project"
    root.mkdir()
    (root / ".git").mkdir()
    caller = root / "caller.f90"
    caller.write_text(
        "program p\n  use bad_parse\n  use empty_parse\n"
        "  use unreadable\n  use first\n  use duplicate\nend program p\n",
        encoding="utf-8",
    )
    bad_parse = root / "bad_parse.f90"
    empty_parse = root / "empty_parse.f90"
    unreadable = root / "unreadable.f90"
    for candidate in (bad_parse, empty_parse, unreadable):
        candidate.write_text(f"module {candidate.stem}\nend module\n", encoding="utf-8")
    first = root / "first.f90"
    first.write_text(
        "module first\n  use support\n  use iso_fortran_env, only: int32\nend module\n"
        "module duplicate\nend module\n",
        encoding="utf-8",
    )
    support = root / "support.f90"
    support.write_text("module support\n  integer :: payload\nend module\n", encoding="utf-8")
    ctx = PassContext()
    entry = _parse_unit(caller)
    read_text = Path.read_text
    parse_module = step3_parse.parse_file_to_source_program
    attempts = []

    def read_if_available(path, *args, **kwargs):
        if path == unreadable:
            raise PermissionError("cannot read module source")
        return read_text(path, *args, **kwargs)

    def parse_if_available(path, includes, compiler):
        candidate = Path(path)
        attempts.append(candidate)
        if candidate == bad_parse:
            raise ValueError("invalid native module source")
        if candidate == empty_parse:
            return None
        return parse_module(path, includes, compiler)

    monkeypatch.setattr(Path, "read_text", read_if_available)
    monkeypatch.setattr(step3_parse, "parse_file_to_source_program", parse_if_available)

    result = FortranASTToHIRPass().run(ctx, {"files": [entry]})

    assert result.ok
    assert attempts == [bad_parse, first, empty_parse, support]
    assert {ctx.source_file_paths[file_id] for file_id in ctx.external_module_file_ids} == {
        str(first), str(support),
    }
    assert len(ctx.source_programs) == 3
    note, = (item for item in result.diagnostics.diagnostics if item.code == "N004")
    assert note.message == f"Skipped external module {bad_parse}: invalid native module source"


def test_native_module_pass_refuses_to_scan_from_excluded_root(tmp_path, monkeypatch):
    excluded = tmp_path / "tests"
    excluded.mkdir()
    caller = excluded / "caller.f90"
    caller.write_text("program p\n  use missing_module\nend program p\n", encoding="utf-8")
    entry = _parse_unit(caller)
    ctx = PassContext()

    def forbid_walk(*args, **kwargs):
        raise AssertionError("native module discovery started in an excluded directory")

    monkeypatch.setattr(os, "walk", forbid_walk)
    result = FortranASTToHIRPass().run(ctx, {"files": [entry]})

    assert result.ok
    assert ctx.source_programs == [ctx.source_program]
    assert set(ctx.source_file_paths.values()) == {str(caller)}
    assert ctx.external_module_file_ids == frozenset()


def test_native_module_pass_reads_source_path_from_serialized_source_identity(tmp_path):
    caller = tmp_path / "caller.f90"
    caller.write_text("program p\nend program p\n", encoding="utf-8")
    entry = _parse_unit(caller)
    ctx = PassContext()
    payload = {"files": [{"status": "ok", "source_program": entry["source_program"]}]}

    result = FortranASTToHIRPass().run(ctx, payload)

    assert result.ok
    assert len(ctx.source_programs) == 1
    assert {path for path in ctx.source_file_paths.values()} == {str(caller)}
    assert ctx.source_file_flag_ids == ctx.source_flag_ids_by_path == {}
