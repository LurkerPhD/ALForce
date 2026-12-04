"""Unit tests for P0 generated C++ readability improvements."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _transpile_f90(tmp_path: Path, stem: str, src: str) -> str:
    src_path = tmp_path / f"{stem}.f90"
    src_path.write_text(src, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": stem, "path": str(src_path), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 8,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": True,
    })
    ctx.output_dir = str(tmp_path / "out")
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    em = ctx._emitted.get(str(src_path), {}) if ctx._emitted else {}
    return em.get("cpp", "")


def test_p0_1_no_redundant_bool_casts_in_relational_logic(tmp_path: Path) -> None:
    cpp = _transpile_f90(
        tmp_path,
        "rel_logic",
        """\
subroutine s(m, n, k, alpha, beta, zero, one, flag)
  integer, intent(in) :: m, n, k
  double precision, intent(in) :: alpha, beta, zero, one
  logical, intent(in) :: flag
  if (m == 0 .or. n == 0 .or. ((alpha == zero .or. k == 0) .and. beta == one)) return
  if (flag .and. m > 0) return
end subroutine s
""",
    )
    assert "static_cast<bool>((m == 0))" not in cpp
    assert "m == 0 || n == 0 || ((alpha == zero || k == 0) && beta == one)" in cpp
    assert "static_cast<bool>(flag) && m > 0" in cpp


def test_p0_1_fold_unary_minus_narrowed_int_literal(tmp_path: Path) -> None:
    cpp = _transpile_f90(
        tmp_path,
        "neg_lit",
        """\
subroutine s(a)
  integer(1), intent(out) :: a
  a = -1_1
end subroutine s
""",
    )
    assert "f2c_i1(-1)" in cpp
    assert "static_cast<f2c_i1>(-(" not in cpp


def test_p0_1_const_logical_actual_uses_f2c_true_false_macros(tmp_path: Path) -> None:
    cpp = _transpile_f90(
        tmp_path,
        "const_logical_arg",
        """\
module m
contains
  subroutine callee(x)
    logical, intent(in) :: x
  end subroutine callee
  subroutine caller()
    call callee(.true.)
    call callee(.false.)
  end subroutine caller
end module m
""",
    )
    assert "F2C_TRUE4" in cpp
    assert "F2C_FALSE4" in cpp
    assert "as_logical(true)" not in cpp
    assert "as_logical(false)" not in cpp
