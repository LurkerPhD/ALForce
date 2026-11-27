"""A constant fold in Path A must not swallow internal exceptions."""

from __future__ import annotations

from pathlib import Path
import pytest

from src.passes import solve_const
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


class _Boom(RuntimeError):
    """Stands in for a fold bug that must never be hidden."""


def _boom(*_args, **_kw):
    raise _Boom("the fold is broken")


def _parse_code(tmp_path: Path, name: str, code: str) -> dict:
    src = tmp_path / name
    src.write_text(code, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": src.stem, "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    return parsed


class TestFoldIntDoesNotSwallow:
    def test_a_raising_fold_reaches_the_caller(self, tmp_path: Path, monkeypatch) -> None:
        """A broken literal fold inside a declaration bound must propagate, never read as 'not foldable'."""
        parsed = _parse_code(
            tmp_path,
            "arr_lit.f90",
            "program p\n  implicit none\n  integer :: a(4)\n  a = 1\nend program p\n",
        )
        monkeypatch.setattr(solve_const, "eval_literal_value", _boom)
        ctx = PassContext.from_config({
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        })
        with pytest.raises(_Boom):
            create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)

    def test_a_raising_fold_behind_a_binary_op_also_reaches_the_caller(
        self, tmp_path: Path, monkeypatch,
    ) -> None:
        """Compound bound expressions ``n + 1`` must also propagate fold bugs."""
        parsed = _parse_code(
            tmp_path,
            "arr_bin.f90",
            "program p\n"
            "  implicit none\n"
            "  integer, parameter :: n = 3\n"
            "  integer :: a(n + 1)\n"
            "  a = 1\n"
            "end program p\n",
        )
        monkeypatch.setattr(solve_const, "apply_binary_semantic_const", _boom)
        ctx = PassContext.from_config({
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        })
        with pytest.raises(_Boom):
            create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)

    def test_a_non_foldable_dynamic_bound_still_runs_cleanly(self, tmp_path: Path) -> None:
        """Non-foldable dynamic dummy bounds return empty fold cases normally, without raising."""
        parsed = _parse_code(
            tmp_path,
            "arr_dyn.f90",
            "subroutine s(n, a)\n"
            "  implicit none\n"
            "  integer, intent(in) :: n\n"
            "  integer, intent(inout) :: a(n)\n"
            "  a(1) = 1\n"
            "end subroutine s\n",
        )
        ctx = PassContext.from_config({
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        })
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
