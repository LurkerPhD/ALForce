"""Unit tests for P1 readability refactorings (COMMON grouping, f2c::alias, etc.)."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _transpile_src(tmp_path: Path, name: str, source: str) -> str:
    stem = Path(name).stem
    f_path = tmp_path / name
    f_path.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": stem, "path": str(f_path), "flags": {}},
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
    em = ctx._emitted.get(str(f_path), {}) if ctx._emitted else {}
    return em.get("cpp", "")


def test_p1_1_grouped_common_ref_decls_and_aliases(tmp_path: Path) -> None:
    """Consecutive same-type common_ref decls are grouped; COMMON aliases use f2c::alias/alias_arr."""
    cpp = _transpile_src(
        tmp_path,
        "p1_common_group.f90",
        """\
subroutine sub()
  common /blk/ a, b, c, d, x, y
  integer :: a, b, c, d
  real :: x, y
  integer :: eq1, eq2
  equivalence (a, eq1), (b, eq2)
  a = 1
  b = 2
  eq1 = eq1 + eq2
  x = 1.0
  y = 2.0
end subroutine sub
""",
    )
    assert "f2c::common_ref<f2c_i4> a, b, c, d;" in cpp
    assert "f2c::common_ref<f2c_r8> x, y;" in cpp
    assert "F2C_COMMON(blk), a, b, c, d, x, y;" in cpp


def test_p1_1_common_scalar_and_array_alias_helpers(tmp_path: Path) -> None:
    """EQUIVALENCE-in-COMMON scalar and array aliases emit f2c::alias and f2c::alias_arr."""
    cpp = _transpile_src(
        tmp_path,
        "p1_common_alias.f90",
        """\
subroutine sub()
  common /zzzzzz/ z(10)
  real :: z
  integer :: iz(10), k
  equivalence (z(1), iz(1)), (z(3), k)
  iz(1) = 42
  k = 7
end subroutine sub
""",
    )
    assert "f2c::alias_arr<f2c_i4, 1>(z, {10})" in cpp
    assert "f2c::alias<f2c_i4>(z, 16)" in cpp


def test_p1_1_equivalence_scalar_alias_uses_f2c_alias(tmp_path: Path) -> None:
    """Procedure-local EQUIVALENCE scalar members use f2c::alias instead of raw reinterpret_cast."""
    cpp = _transpile_src(
        tmp_path,
        "p1_equiv_alias.f90",
        """\
subroutine sub()
  integer :: i1, i2
  real :: r2
  equivalence (i1, i2, r2)
  i1 = 1
  i2 = 2
  r2 = 3.0
end subroutine sub
""",
    )
    assert "f2c_i4& i1 = f2c::alias<f2c_i4>(_f2c_equiv_sub_i1);" in cpp
    assert "f2c_i4& i2 = f2c::alias<f2c_i4>(i1);" in cpp
    assert "f2c_r8& r2 = f2c::alias<f2c_r8>(i1);" in cpp


def test_p1_2_entry_subroutine_single_impl_and_stubs(tmp_path: Path) -> None:
    """Multi-ENTRY subroutine emits one static _impl + thin extern C stubs."""
    cpp = _transpile_src(
        tmp_path,
        "p1_entry_sub.f90",
        """\
subroutine psub(a, b)
  integer :: a, b, c
  save :: c
  c = a + b
  return
  entry esub1(a)
  c = a + 10
  return
  entry esub2(b, d)
  integer :: d
  d = b + c
  return
end subroutine psub
""",
    )
    assert "static void _f2c_impl_psub_(int _f2c_entry_idx," in cpp
    assert "switch (_f2c_entry_idx)" in cpp
    assert "_f2c_absent_a" in cpp
    assert "_f2c_absent_b" in cpp
    assert "_f2c_absent_d" in cpp
    assert cpp.count("_f2c_impl_psub_(") >= 4
    assert cpp.count("goto _f2c_entry_0;") == 1
    assert cpp.count("goto _f2c_entry_1;") == 1


def test_p1_3_prologue_alt_return_and_arith_if(tmp_path: Path) -> None:
    """P1-3 drops void* prologue comment and simplifies alt-return and 2-target arithmetic IF."""
    cpp = _transpile_src(
        tmp_path,
        "p1_ctrl_flow.f90",
        """\
subroutine callee(k, *)
  integer :: k
  if (k == 1) return 1
end subroutine callee

subroutine caller(n)
  integer :: n
  call callee(n, *10)
  if (n - 1) 10, 20, 20
10 continue
  n = n + 1
20 continue
  if (n) 10, 20, 30
30 continue
end subroutine caller
""",
    )
    assert "// Restore typed references from void*" not in cpp
    assert "_f2c_alt_return" not in cpp
    assert "== 1)" in cpp
    assert "goto label_10;" in cpp
    assert "else {" in cpp
    assert "_f2c_ai_val_" not in cpp


def test_p1_4_omits_empty_poly_specializations_and_omitted_tag_guard(tmp_path: Path) -> None:
    """P1-4 omits empty poly_bindings/poly_final specializations and F2C_STRUCT_CTOR_OMITTED_T."""
    f_path = tmp_path / "p1_poly_mod.f90"
    f_path.write_text(
        """\
module p1_poly_mod
  implicit none
  type :: plain_t
    integer :: x = 0
    integer, allocatable :: arr(:)
  end type plain_t
  type :: fin_t
    integer :: v = 0
  contains
    final :: fin_destroy
  end type fin_t
contains
  subroutine fin_destroy(self)
    type(fin_t), intent(inout) :: self
    self%v = 0
  end subroutine fin_destroy
end module p1_poly_mod
""",
        encoding="utf-8",
    )
    pre = _build_preproc_file_record(
        {"id": "p1_poly_mod", "path": str(f_path), "flags": {}},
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
    hdr = (ctx._emitted.get(str(f_path), {}) if ctx._emitted else {}).get("h", "")
    assert "F2C_STRUCT_CTOR_OMITTED_T" not in hdr
    assert "poly_bindings<::plain_t>" not in hdr
    assert "poly_final<::plain_t>" not in hdr
    assert "poly_final<::fin_t>" in hdr
