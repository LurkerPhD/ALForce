"""Regression unit tests for Stage C Cluster 2 (M5 & M8) fixes."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _convert(
    tmp_path: Path, name: str, source: str, *, fixed: bool = False, saveall: bool = False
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
            "saveall": saveall,
        }
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    errs = [(d.code, d.message) for d in res.diagnostics.errors()]
    em = ctx._emitted.get(str(src), {}) if ctx._emitted else {}
    return res.ok, errs, em.get("h", ""), em.get("cpp", "")


def test_cmplx_downcast_and_gnu_complex_kind_clamp(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "cmplx_downcast_gnu.f90",
        """\
program p
  complex(8) :: a = (1.0d0, -1.0d0)
  complex(4) :: sa
  sa = cmplx(a)
  if (complex(1_1, -1_2) /= (1.0, -1.0)) stop 1
end program
""",
    )
    assert ok, errs
    assert "f2c::cmplx_float(a)" in cpp
    assert "f2c_c4" not in cpp


def test_oldstyle_inline_data_repeat_and_char_to_int(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "oldstyle_char_int.f",
        """\
      program p
      integer l(3) /2*2, 1/
      integer nm1
      nm1 = 'RBE1'
      end
""",
        fixed=True,
    )
    assert ok, errs
    assert "{2, 2, 1}" in cpp
    assert 'f2c::hollerith<f2c_i4>("RBE1")' in cpp


def test_char_array_ctor_substr_implied_do_typed(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "substr_ido_ctor.f90",
        """\
program p
  integer :: i
  character(*), parameter :: s = 'abcdef'
  character(*), parameter :: t = transfer([(s(i:i), i=1,len(s))], s)
  print *, t
end program
""",
    )
    assert ok, errs
    assert "ac_values<f2c_i4>" not in cpp


def test_assigned_goto_save_and_target_dummy_ref(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "assign_save_and_target.f90",
        """\
subroutine s(n)
  integer, intent(in) :: n
  integer, save :: icont
  if (n == 1) then
    assign 100 to icont
    return
  end if
  go to icont, (100)
100 continue
end subroutine

program p
  integer :: i = 1
  call init(i)
contains
  function new_ptr(d) result(res)
    integer, target, intent(in) :: d
    integer, pointer :: res
    res => d
  end function
  subroutine init(d)
    integer, intent(in) :: d
    integer, pointer :: r
    r => new_ptr(d)
  end subroutine
end program
""",
    )
    assert ok, errs
    assert "static f2c_i4 _f2c_assign_icont = 0;" in cpp
    assert "const f2c_i4& d =" in cpp


def test_short_circuit_and_member_ptr_section_and_char_fmt_dummy(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "sc_dep_fmt.f90",
        """\
module m
  type t1
    integer, allocatable :: data(:)
  end type
contains
  subroutine s(t, d)
    type(t1), pointer :: t
    integer, pointer :: d(:)
    d => t%data(2:4)
  end subroutine
  subroutine prt(fmt, n)
    character*1 :: fmt(10)
    integer :: n
    write(6, fmt) n
  end subroutine
end module
program p
  logical :: f = .false.
  f = f .and. chk()
contains
  logical function chk()
    chk = .true.
  end function
end program
""",
    )
    assert ok, errs
    assert "static_cast<bool>(f) &&" in cpp
    assert "ptr_array_bind_section" in cpp
    assert "_array_fmt_text(fmt)" in cpp
