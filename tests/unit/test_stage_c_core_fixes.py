"""Regression unit tests for Stage C Cluster 1 (core) fixes."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _convert(
    tmp_path: Path, name: str, source: str, *, fixed: bool = False
) -> tuple[bool, list[tuple[str, str]], str, str]:
    src = tmp_path / name
    src.write_text(source, encoding="utf-8")
    flags = {"fixed": True} if fixed else {}
    pre = _build_preproc_file_record({"id": src.stem, "path": str(src), "flags": flags}, [str(tmp_path)], "gfortran")
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        }
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    errs = [(d.code, d.message) for d in res.diagnostics.errors()]
    em = ctx._emitted.get(str(src), {}) if ctx._emitted else {}
    return res.ok, errs, em.get("h", ""), em.get("cpp", "")


def test_end_file_two_word_io_statement_does_not_end_unit(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "endfile_io.f90",
        """\
program p
  implicit none
  integer :: n
  open(10, status='scratch')
  write(10, '(A)') 'x'
  end file (10)
  n = 7
  print *, n
end program
""",
    )
    assert ok, errs
    assert cpp.count("MAIN__") == 2  # definition + call in main
    assert "n = 7;" in cpp


def test_dec_type_print_alias_lowers_to_write6(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "dec_type_io.f90",
        """\
program p
  character(*), parameter :: fmtstr = "(A4)"
  type *, 'hi'
  type 10, 'abcd'
  type fmtstr, 'efgh'
10 format(A4)
end program
""",
    )
    assert ok, errs
    assert 'f2c::write(6), "hi";' in cpp
    assert 'f2c::write(6, "(A4)"), "abcd";' in cpp
    assert 'f2c::write(6, fmtstr), "efgh";' in cpp


def test_poly_array_whole_slice_uses_empty_initializer_list(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "poly_slice.f90",
        """\
program p
  type :: t
    integer :: j
  end type t
  class(t), pointer :: ct(:)
  integer :: m(3) = [1, 2, 3]
  allocate(ct(3))
  ct(:)%j = m
end program
""",
    )
    assert ok, errs
    assert "ct.slice({})" in cpp
    assert "std::nullopt" not in cpp


def test_module_named_complex_and_data_named_variable(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "mod_complex_and_data.f90",
        """\
module complex
  implicit none
  type :: cx
    integer :: re
    integer :: n_s
  end type cx
end module complex

program p
  use complex
  implicit none
  type(cx) :: data
  data%re = 1
  data%n_s = 5
end program p
""",
    )
    assert ok, errs
    assert "data.re = 1;" in cpp
    assert "data.n_s = 5;" in cpp


def test_findloc_scalar_dim1_and_transfer_component_constant_fold(tmp_path: Path) -> None:
    ok, errs, h, cpp = _convert(
        tmp_path,
        "fold_findloc_transfer.f90",
        """\
module m
  implicit none
  integer, parameter :: n = 5
  character(len=1), parameter :: s(n) = 'a'
  type :: a
    character(len=1) :: t(n) = transfer('abcde', s)
  end type a
end module m

program p
  use m
  implicit none
  integer, parameter :: e = findloc([(1.,0.),(2.,1.)], (2.,1.), dim=1)
  type(a) :: c
  print *, e, c%t
end program p
""",
    )
    assert ok, errs
    assert "static f2c_i4 e = 2;" in cpp
    assert "transfer(" not in h
    assert '{"a", "b", "c", "d", "e"}' in h


def test_char_result_parameter_order_and_pointer_char_value(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "char_res_ptr.f90",
        """\
pure function double(string)
  character(len=*), intent(in) :: string
  character(len=len(string)*2) :: double
  double = string // string
end function double

program main
  implicit none
  interface
    pure function double(string)
      character(len=*), intent(in) :: string
      character(len=len(string)*2) :: double
    end function double
  end interface
  character(len=10), target :: t = 'abc'
  character(len=10), pointer :: p
  p => t
  print *, len(f3(p)), len(f5(p))
contains
  function f3(string)
    integer, parameter :: l1 = 30
    character(len=*), pointer :: string
    character(len=len(string) + l1 + 5) :: f3
    f3 = ''
  end function f3
  function f5(string)
    character(len=*), pointer :: string
    character(len=len(double(string))) :: f5
    f5 = ''
  end function f5
end program main
""",
    )
    assert ok, errs
    idx_l1 = cpp.find("static f2c_i4 l1 = 30;")
    idx_res = cpp.find("f3.resize(")
    assert 0 <= idx_l1 < idx_res
    assert "char_value(f2c::target_object(" not in cpp


def test_dec_structure_and_nested_record(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "dec_struct.f",
        """\
      program p
      structure /point_st/
        real x
      end structure
      structure /rect_st/
        record /point_st/ top_left
      end structure
      record /rect_st/ r
      r.top_left.x = 1.0
      end
""",
        fixed=True,
    )
    assert ok, errs
    assert "r.top_left.x = 1.0;" in cpp or "r.top_left.x = 1.0f;" in cpp
