"""Unit tests for Phase 4.1b M5 scalar, control-flow, array, and intrinsic contracts."""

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


def test_assigned_goto_preserves_integer_variable(tmp_path: Path) -> None:
    """ASSIGN statement uses shadow variable so ordinary integer assignments do not clobber jump target."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "assigned_goto.f",
        """\
      program p
      assign 15 to i
      i = 20
      assign 10 to i
      print *, i
      goto i (10, 15)
      goto i
10    continue
      stop 0
15    continue
      stop 1
      end program p
""",
    )
    assert ok, errs
    assert "_f2c_assign_i = 0;" in cpp
    assert "_f2c_assign_i = 15;" in cpp
    assert "i = 20;" in cpp
    assert "switch (_f2c_assign_i)" in cpp


def test_array_init_section_and_elem_substr_write(tmp_path: Path) -> None:
    """Elemental substring write, dynamic TRIM constructor, and strided sections convert cleanly."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "arr_substr_trim.f90",
        """\
program p
  implicit none
  character(len=4) :: c(3)
  character(len=2) :: d(3)
  c = ['abcd', '1234', 'wxyz']
  c(:)(1:2) = c(2)(2:3)
  d = 'a'
  d = (/ (/ trim(d(1)), 'a' /)//'c', 'cd' /)
  print *, [c(3:1:-2)]
end program p
""",
    )
    assert ok, errs
    assert "f2c::elem_substr_write(" in cpp
    assert "f2c::fstring_dyn" in cpp
    assert "f2c::ac_values<" in cpp


def test_volatile_typed_intrinsics_and_hollerith_eq(tmp_path: Path) -> None:
    """VOLATILE/ASYNCHRONOUS/PROTECTED attributes, bare typed intrinsics, and Hollerith .EQ. convert."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "vol_holl.f90",
        """\
module m
  implicit none
  integer, protected :: pvar = 1
  integer, asynchronous :: avar
contains
  subroutine s(iv)
    integer, volatile :: iv
    integer :: ih
    real(8) :: r
    logical :: a, b
    r = dfloat(iv)
    ih = idim(iv, 2)
    a = .true.
    b = .false.
    if (and(a, b) .or. xor(a, b)) ih = ih + 1
    if (ih .eq. 4Htest) ih = 0
  end subroutine s
end module m
""",
    )
    assert ok, errs
    assert 'f2c::hollerith<f2c_i4>("test")' in cpp
    assert "static_cast<double>(iv)" in cpp
    assert "f2c::dim_int(iv, 2)" in cpp
    assert "bool(a) && bool(b) || bool(a) != bool(b)" in cpp


def test_inquiry_transfer_reshape_mask_and_boz(tmp_path: Path) -> None:
    """RESHAPE with ORDER and omitted PAD, TRANSFER rank, MASK binding, and BOZ/LEADZ argument width."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "reshape_boz.f90",
        """\
program p
  implicit none
  integer, parameter :: lz1 = leadz(1_1)
  integer, parameter :: pc = popcnt(int(z'0F00F00080000001', 8))
  integer :: src(6), ord(3), res(2, 1, 3), m(4)
  real(8) :: xr
  logical :: mask(6)
  data ord /3, 1, 2/
  data src /1, 2, 3, 4, 5, 6/
  data xr /1.0_8/
  data mask /.true., .false., .true., .false., .true., .false./
  if (lz1 /= 7) stop 1
  if (pc /= 10) stop 2
  res = reshape(src, [2, 1, 3], order=ord)
  m = maxloc(src, 1, mask)
  if (transfer(xr, 1_8) == 0_8) stop 3
end program p
""",
    )
    assert ok, errs
    assert "lz1 = 7;" in cpp
    assert "pc = 10;" in cpp
    assert "f2c::reshape<3>(src" in cpp
    assert "{}" in cpp
    assert "f2c::maxloc<f2c_i4>(src, 1, mask)" in cpp
    assert "f2c::transfer(" in cpp


def test_param_char_arrays_substr_index_sign_transfer_and_bounds(tmp_path: Path) -> None:
    """Implied CHARACTER(*) arrays, elemental INDEX, copysign(-0.0), nested TRANSFER, high-byte octal, and (X) bounds."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "fold_all.f90",
        """\
program p
  implicit none
  character(*), parameter :: s(2) = ['ab12', 'cd34']
  character(*), parameter :: t(*) = s(:)(1:2)
  integer, parameter :: idx(2) = index(['alpha', 'beta '], ['l', 't'])
  real, parameter :: zneg = -0.0
  real, parameter :: sg = sign(1.0, zneg)
  real(8), parameter :: rt = transfer(transfer(2.5_8, [.true.]), 0.0_8)
  integer :: x2(7:11, 8:9)
  if (t(1) /= 'ab' .or. t(2) /= 'cd') stop 1
  if (any(idx /= [2, 3])) stop 2
  if (sg > 0.0) stop 3
  if (rt /= 2.5_8) stop 4
  if (char(254) /= char(254)) stop 5
  if (any(lbound((x2)) /= [1, 1])) stop 6
  if (any(ubound((x2)) /= [5, 2])) stop 7
end program p
""",
    )
    assert ok, errs
    assert 'idx = {2, 3};' in cpp
    assert "f2c::lbound_expr<f2c_i4>(x2)" in cpp
    assert "f2c::shape<f2c_i4>(x2)" in cpp
    assert "f2c::str_rel_ne(" in cpp


def test_nested_multi_item_implied_do_and_logical_io(tmp_path: Path) -> None:
    """Nested multi-item ImpliedDo captures loop vars and LOGICAL*1/2 list-directed IO wraps values."""
    ok, errs, cpp = _convert_source(
        tmp_path,
        "ido_logical_io.f90",
        """\
program p
  implicit none
  integer :: i, j, a(4)
  logical(kind=1) :: l1
  logical(kind=2) :: l2
  character(len=20) :: buf
  l1 = .true.
  l2 = .false.
  a = [((i * 10 + j, j = 1, 2), i = 1, 2)]
  print *, l1, l2
  write(buf, *) l1, ((i + j, i, j = 1, 2), i = 1, 2)
end program p
""",
    )
    assert ok, errs
    assert "f2c_i4 i" in cpp
    assert "f2c_i4 j" in cpp
    assert "f2c::as_logical(" in cpp
    assert "std::make_tuple(" in cpp
