"""Unit tests for module USE visibility (PRIVATE/PUBLIC) and cycle detection in Path A."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _run_fortran(tmp_path: Path, code: str):
    p = tmp_path / "t.f90"
    p.write_text(code, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": "t", "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    return ctx, create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)


class TestPrivateVisibility:
    def test_default_private_hides_vars(self, tmp_path: Path) -> None:
        base = (
            "module m\n"
            "  implicit none\n"
            "  private\n"
            "  public :: pub\n"
            "  integer :: pub = 1\n"
            "  integer :: secret = 2\n"
            "end module m\n"
        )
        _c1, ok_res = _run_fortran(
            tmp_path,
            base + "program p\n  use m\n  implicit none\n  integer :: x\n  x = pub\nend program p\n",
        )
        assert ok_res.ok, [d.message for d in ok_res.diagnostics.errors()]

        _c2, bad_res = _run_fortran(
            tmp_path,
            base + "program p\n  use m, only: secret\nend program p\n",
        )
        assert not bad_res.ok
        assert any("PRIVATE" in d.message or "E_CONFLICT" in d.code for d in bad_res.diagnostics.errors())

    def test_private_attribute_hides_var(self, tmp_path: Path) -> None:
        base = (
            "module m\n"
            "  implicit none\n"
            "  integer :: a = 1\n"
            "  integer, private :: b = 2\n"
            "end module m\n"
        )
        _c1, ok_res = _run_fortran(
            tmp_path,
            base + "program p\n  use m\n  implicit none\n  integer :: x\n  x = a\nend program p\n",
        )
        assert ok_res.ok, [d.message for d in ok_res.diagnostics.errors()]

        _c2, bad_res = _run_fortran(
            tmp_path,
            base + "program p\n  use m\n  implicit none\n  integer :: x\n  x = b\nend program p\n",
        )
        assert not bad_res.ok

    def test_public_default_imports_all(self, tmp_path: Path) -> None:
        _c, res = _run_fortran(
            tmp_path,
            "module m\n  implicit none\n  integer :: x = 1, y = 2\nend module m\n"
            "program p\n  use m\n  implicit none\n  integer :: z\n  z = x + y\nend program p\n",
        )
        assert res.ok, [d.message for d in res.diagnostics.errors()]

    def test_private_default_with_public_list(self, tmp_path: Path) -> None:
        base = (
            "module m\n"
            "  implicit none\n"
            "  private\n"
            "  public :: b\n"
            "  integer :: a = 1, b = 2\n"
            "end module m\n"
        )
        _c1, ok_res = _run_fortran(
            tmp_path,
            base + "program p\n  use m\n  implicit none\n  integer :: z\n  z = b\nend program p\n",
        )
        assert ok_res.ok, [d.message for d in ok_res.diagnostics.errors()]

        _c2, bad_res = _run_fortran(
            tmp_path,
            base + "program p\n  use m\n  implicit none\n  integer :: z\n  z = a\nend program p\n",
        )
        assert not bad_res.ok


class TestUseCycleDetection:
    def test_no_cycle(self, tmp_path: Path) -> None:
        _c, res = _run_fortran(
            tmp_path,
            "module b\nend module b\n"
            "module a\n  use b\nend module a\n"
            "program p\n  use a\nend program p\n",
        )
        assert res.ok, [d.message for d in res.diagnostics.errors()]

    def test_direct_self_cycle(self, tmp_path: Path) -> None:
        _c, res = _run_fortran(
            tmp_path,
            "module a\n  use a\nend module a\n"
            "program p\n  use a\nend program p\n",
        )
        assert not res.ok
        cycles = [d for d in res.diagnostics.errors() if "circular" in d.message.lower()]
        assert cycles and "a" in cycles[0].message.lower()

    def test_two_module_cycle(self, tmp_path: Path) -> None:
        _c, res = _run_fortran(
            tmp_path,
            "module a\n  use b\nend module a\n"
            "module b\n  use a\nend module b\n"
            "program p\n  use a\nend program p\n",
        )
        assert not res.ok
        cycles = [d for d in res.diagnostics.errors() if "circular" in d.message.lower()]
        assert cycles
        msg = cycles[0].message.lower()
        assert "a" in msg and "b" in msg

    def test_transitive_cycle(self, tmp_path: Path) -> None:
        _c, res = _run_fortran(
            tmp_path,
            "module a\n  use b\nend module a\n"
            "module b\n  use c\nend module b\n"
            "module c\n  use a\nend module c\n"
            "program p\n  use a\nend program p\n",
        )
        assert not res.ok
        cycles = [d for d in res.diagnostics.errors() if "circular" in d.message.lower()]
        assert cycles


class TestPipelineWiring:
    def test_visibility_wired_through_ast_to_hir(self, tmp_path: Path) -> None:
        src = (
            "module m\n"
            "  implicit none\n"
            "  private\n"
            "  public :: pub\n"
            "  integer :: pub = 1\n"
            "  integer :: secret = 2\n"
            "end module m\n"
            "program p\n"
            "  use m\n"
            "  integer :: x\n"
            "  x = pub\n"
            "end program p\n"
        )
        p = tmp_path / "t.f90"
        p.write_text(src, encoding="utf-8")
        preproc = _build_preproc_file_record(
            {"id": "t", "path": str(p), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext()
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]

        bad = tmp_path / "t_bad.f90"
        bad.write_text(
            src.replace("  integer :: x\n  x = pub", "  implicit none\n  integer :: x\n  x = secret"),
            encoding="utf-8",
        )
        bad_pre = _build_preproc_file_record(
            {"id": "t_bad", "path": str(bad), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        bad_parsed = _parse_file_worker(bad_pre)
        bad_res = create_full_pipeline().run(PassContext(), {"step": "parse", "files": [bad_parsed]}, fail_fast=False)
        assert not bad_res.ok
