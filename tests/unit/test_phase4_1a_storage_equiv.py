"""Unit tests for Phase 4.1a storage, EQUIVALENCE, DATA, Cray pointer, and ABI fixes."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _convert_source(
    tmp_path: Path,
    filename: str,
    source: str,
    *,
    int_width: int = 4,
    real_width: int = 4,
) -> tuple[bool, list[tuple[str, str]], str]:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": src.stem, "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {
            "int_width": int_width,
            "real_width": real_width,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        }
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    errs = [(d.code, d.message) for d in res.diagnostics.errors()]
    cpp = ""
    if ctx._emitted and str(src) in ctx._emitted:
        cpp = ctx._emitted[str(src)]["cpp"]
    return res.ok, errs, cpp


def test_equivalence_parameter_subscript_and_linear_2d(tmp_path: Path) -> None:
    """EQUIVALENCE handles PARAMETER subscripts and F77 linear 1D indexing on 2D arrays."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "eq_param.f",
        """\
      program p
      parameter (ione = 1)
      integer a(2, 2), b, c(2), d
      equivalence (a(2), b), (c(ione), d)
      a(2, 1) = 42
      d = 7
      end program p
""",
    )
    assert ok, errs
    assert "4" in cpp


def test_hollerith_character_data_and_inline_decl_init(tmp_path: Path) -> None:
    """Hollerith DATA into CHARACTER decodes chars cleanly and inline /4H.../ decl init works."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "holl.f",
        """\
      program p
      character*4 c
      integer code / 4HCASE /
      data c / 4HABCD /
      print *, c, code
      end program p
""",
    )
    assert ok, errs
    assert '"ABCD"' in cpp
    assert "4HABCD" not in cpp
    assert 'f2c::hollerith<f2c_i4>("CASE")' in cpp


def test_hollerith_integer_respects_i8_width(tmp_path: Path) -> None:
    """Default-kind INTEGER Hollerith DATA uses int_width (f2c_i8) under -i8."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "holl_i8.f",
        """\
      program p
      integer code
      data code / 4HPLT1 /
      print *, code
      end program p
""",
        int_width=8,
    )
    assert ok, errs
    assert 'f2c::hollerith<f2c_i8>("PLT1")' in cpp


def test_byte_declaration_and_implicit_byte(tmp_path: Path) -> None:
    """BYTE declarations and IMPLICIT BYTE map cleanly to 1-byte INTEGER."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "byte_test.f",
        """\
      program p
      implicit byte (b)
      byte x
      x = 12
      bvar = 3
      print *, x, bvar
      end program p
""",
    )
    assert ok, errs
    assert "f2c_i1 x" in cpp
    assert "f2c_i1 bvar" in cpp


def test_cray_pointer_implicit_none_dynamic_bounds_and_free(tmp_path: Path) -> None:
    """Cray pointers work under IMPLICIT NONE with unreferenced pairs, dynamic bounds, and CALL FREE."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "cray_p.f",
        """\
      subroutine sub(n)
      implicit none
      integer n
      integer b(n)
      pointer (ib, b), (unused_p, unused_t)
      integer unused_t
      ib = malloc(4 * n)
      b(1) = 9
      call free(ib)
      end subroutine sub
""",
    )
    assert ok, errs
    assert "f2c::free(ib);" in cpp
    assert "free_" not in cpp
    assert "ptrdiff_t" in cpp


def test_fixed_form_spaced_identifiers_and_blockdata_init(tmp_path: Path) -> None:
    """Fixed-form spaced identifiers merge without splitting and BLOCK DATA uses expected prefix."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "spaced.f",
        """\
      block data bd
      common /l15 l8/ t sub 0
      data t sub 0 / 5 /
      end
      program p
      common /l15 l8/ t sub 0
      print *, t sub 0
      end program p
""",
    )
    assert ok, errs
    assert "l15l8_" in cpp
    assert "_f2c_blockdata_init_" in cpp


def test_complex_star_size_vs_kind_selector(tmp_path: Path) -> None:
    """COMPLEX*16 maps to f2c_c16 (component kind 8) rather than f2c_c32."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "cplx.f",
        """\
      program p
      complex*16 z1
      complex*8 z2
      complex(8) z3
      z1 = (1.0d0, 2.0d0)
      z2 = (1.0, 2.0)
      z3 = z1
      end program p
""",
    )
    assert ok, errs
    assert "f2c_c16 z1" in cpp
    assert "f2c_c8 z2" in cpp
    assert "f2c_c16 z3" in cpp
    assert "f2c_c32" not in cpp


def test_tu_common_data_init_and_module_equiv_initializer(tmp_path: Path) -> None:
    """Subroutine COMMON DATA initializes at TU scope and module EQUIVALENCE keeps member = init."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "tu_data.f90",
        """\
module m
  real(8) :: val = 1.75d0
  real(8) :: alias_v
  equivalence (val, alias_v)
end module m

subroutine s
  common /blk/ k
  data k / 99 /
  k = k + 1
end subroutine s
""",
    )
    assert ok, errs
    assert "_f2c_mod_m_equiv_val" in cpp
    assert cpp.count("_f2c_tu_data_init_") >= 2


def test_labeled_end_statement_and_entry_assumed_char_dummy(tmp_path: Path) -> None:
    """Labeled END emits target label and ENTRY dummies accept CHARACTER*(*)."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "lbl_end.f",
        """\
      subroutine s1(x)
      character*(*) x
      entry e2(x)
      return
      end
      program p
      goto 20
      print *, 1
20    end
""",
    )
    assert ok, errs
    assert "label_20:" in cpp
