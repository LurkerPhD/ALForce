"""Unit tests for Phase 4.2b-2 calls, dummy procedures, intrinsics, and I/O groups."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import FileCompileFlags, PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _convert_sources(
    tmp_path: Path,
    files: list[tuple[str, str]],
    *,
    int_width: int = 4,
    real_width: int = 4,
    fortran_compiler: str = "gfortran",
    per_file_flags: dict[str, FileCompileFlags] | None = None,
) -> tuple[bool, list[tuple[str, str]], dict[str, str]]:
    parsed_files: list[dict] = []
    paths: list[Path] = []
    for filename, source in files:
        src = tmp_path / filename
        src.write_text(source, encoding="utf-8")
        fl = (per_file_flags or {}).get(filename)
        flags_dict = (
            {
                "int_width": fl.int_width,
                "real_width": fl.real_width,
                "fno_automatic": fl.fno_automatic,
                "finit_local_zero": fl.finit_local_zero,
            }
            if fl is not None
            else {}
        )
        pre = _build_preproc_file_record(
            {"id": src.stem, "path": str(src), "flags": flags_dict},
            [str(tmp_path)],
            fortran_compiler,
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)
        paths.append(src)
    ctx = PassContext.from_config(
        {
            "int_width": int_width,
            "real_width": real_width,
            "name_suffix": "_",
            "fortran_compiler": fortran_compiler,
            "saveall": False,
        }
    )
    if per_file_flags:
        ctx.file_flags = {
            str(tmp_path / fname): fl for fname, fl in per_file_flags.items()
        }
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    errs = [(d.code, d.message) for d in res.diagnostics.errors()]
    cpp_by_name: dict[str, str] = {}
    if ctx._emitted:
        for p in paths:
            if str(p) in ctx._emitted:
                cpp_by_name[p.name] = ctx._emitted[str(p)]["cpp"]
    return res.ok, errs, cpp_by_name


def test_norm2_overflow_safe_and_repeat_dynamic_len(tmp_path: Path) -> None:
    """NORM2 folds huge values via math.hypot and dynamic REPEAT has unknown result length."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "norm2_rep.f90",
                """\
program p
  implicit none
  real(8), parameter :: x(2) = [huge(1.0_8) * 0.5_8, huge(1.0_8) * 0.5_8]
  real(8), parameter :: y = norm2(x)
  integer :: n
  character(len=2) :: s
  n = 3
  s = 'ab'
  call sink(repeat(s, n))
  if (y <= 0.0_8) stop 1
contains
  subroutine sink(t)
    character(len=*), intent(in) :: t
    if (len(t) /= 6) stop 2
  end subroutine sink
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["norm2_rep.f90"]
    assert "f2c::repeat" in cpp


def test_fixed_form_spaced_declarator_and_implicit_dummy_proc(tmp_path: Path) -> None:
    """Fixed-form space-separated bare declarators coalesce and implicit dummies act as procedures."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "spaced_dummy.f",
                """\
      SUBROUTINE APPLY(FN, RES)
      INTEGER RES
      RES = FN(4)
      END
      INTEGER FUNCTION INC(K)
      INTEGER K
      INC = K + 1
      END
      PROGRAM P
      INTEGER A OR B, OUTV
      EXTERNAL INC
      A OR B = 7
      CALL APPLY(INC, OUTV)
      IF (A OR B .NE. 7 .OR. OUTV .NE. 5) STOP 1
      END
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["spaced_dummy.f"]
    assert "aorb" in cpp
    assert "_p_fn" in cpp


def test_intrinsic_actual_merge_ordered_and_selected_real_kind(tmp_path: Path) -> None:
    """INTRINSIC actuals bind canonical helpers, MERGE keeps ordered evaluation, and SELECTED_REAL_KIND pads."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "intr_merge.f90",
                """\
subroutine check_sin(f, x, y)
  interface
    real function f(a)
      real, intent(in) :: a
    end function f
  end interface
  real, intent(in) :: x
  real, intent(out) :: y
  y = f(x)
end subroutine check_sin

program p
  implicit none
  intrinsic sin
  integer, parameter :: rk = selected_real_kind(radix=2)
  integer :: a, b, c
  real :: r
  call check_sin(sin, 0.0, r)
  a = 1
  b = 2
  c = merge(a, b, a < b)
  if (rk < 1 .or. c /= 1) stop 1
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["intr_merge.f90"]
    assert "f2c::merge_ordered" in cpp


def test_optional_min_max_explicit_pairs_and_wide_implied_do(tmp_path: Path) -> None:
    """MIN/MAX with OPTIONAL dummies emit std::pair elements and ImpliedDo keeps INTEGER(8) counter."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "opt_mm_ido.f90",
                """\
program p
  implicit none
  integer(8) :: i8
  integer(8) :: a(2)
  a = [(i8, i8 = 1_8, 2_8)]
  if (m1(1, 2) /= 2 .or. a(2) /= 2_8) stop 1
contains
  integer function m1(x, y, z)
    integer, intent(in) :: x, y
    integer, optional, intent(in) :: z
    m1 = max(x, y, z)
  end function m1
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["opt_mm_ido.f90"]
    assert "std::pair<bool, f2c_i4>" in cpp
    assert "max_optional" in cpp


def test_per_file_compile_options_and_complex16_function_kind(tmp_path: Path) -> None:
    """Per-file flags control -finit-local-zero / width and COMPLEX*16 FUNCTION keeps kind 8."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "cx_fn.f90",
                """\
complex*16 function zbeg(n)
  integer, intent(in) :: n
  zbeg = dcmplx(dble(n), 1.0d0)
end function zbeg

program p
  implicit none
  complex*16 :: zbeg, z
  integer :: k
  z = zbeg(k + 3)
  if (dble(z) /= 3.0d0) stop 1
end program p
""",
            )
        ],
        per_file_flags={"cx_fn.f90": FileCompileFlags(finit_local_zero=True)},
    )
    assert ok, errs
    cpp = cpps["cx_fn.f90"]
    assert "f2c_c16 F2C_ABI_PROC(zbeg)" in cpp
    assert "f2c_i4 k = {0};" in cpp


def test_array_substring_descriptor_copyout(tmp_path: Path) -> None:
    """Array substrings passed to assumed-shape INTENT(INOUT) dummies repack and copy back via elem_substr_write."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "arr_sub.f90",
                """\
program p
  implicit none
  character(len=6) :: c(2)
  c = ['abcdef', 'ghijkl']
  call foo(c(:)(2:4))
contains
  subroutine foo(x)
    character(len=*), intent(inout) :: x(:)
    x = 'XYZ'
  end subroutine foo
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["arr_sub.f90"]
    assert "f2c::char_array_pack" in cpp
    assert "f2c::elem_substr_write(" in cpp


def test_write_hoisting_paren_groups_and_ifort_call_function(tmp_path: Path) -> None:
    """Single-item WRITE hoists user call, multi-item does not; paren IO groups flatten; ifort allows CALL fn(4h****)."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "io_ifort.f",
                """\
      INTEGER FUNCTION MCHAR(KHAR)
      INTEGER KHAR
      MCHAR = KHAR
      WRITE(*,*) KHAR
      END
      PROGRAM P
      INTEGER A, B
      A = 3
      B = 4
      WRITE(*,*) (-A*2, -B*3)
      WRITE(*,*) A, MCHAR(1)
      WRITE(*,*) MCHAR(2)
      CALL MCHAR(4H****)
      END
""",
            )
        ],
        fortran_compiler="ifort",
    )
    assert ok, errs
    cpp = cpps["io_ifort.f"]
    assert cpp.count("auto _f2c_io_tmp_") == 1
    assert "f2c::hollerith<f2c_i4>" in cpp


def test_assumed_rank_dummy_rank0_descriptor_and_forwarding(tmp_path: Path) -> None:
    """Assumed-rank a(..) binds f2c::array<T, 0, f2c::abi> and forwards across multi-rank calls."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "assumed_rank.f90",
                """\
program p
  implicit none
  integer :: a2(2, 3), a1(4)
  a2 = 1
  a1 = 2
  call check_outer(a2)
  call check_outer(a1)
  call check_outer(7)
contains
  integer function count_elems(x)
    integer, intent(in) :: x(..)
    count_elems = size(x)
  end function count_elems

  subroutine check_outer(y)
    integer, intent(in) :: y(..)
    if (count_elems(y) < 1) stop 1
  end subroutine check_outer
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["assumed_rank.f90"]
    assert "f2c::array<f2c_i4, 0, f2c::abi>&" in cpp
    assert "::from_scalar(" in cpp


def test_assumed_rank_runtime_rank_and_char_array_forwarding(tmp_path: Path) -> None:
    """RANK(x(..)) stays runtime f2c::rank and assumed-shape CHARACTER dummy forwards via descriptor."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "rank_char_fwd.f90",
                """\
module m_rk_ch
  implicit none
contains
  integer function rk_of(x)
    real, intent(in) :: x(..)
    rk_of = rank(x)
  end function rk_of

  pure function echo_ch(s)
    character(len=*), dimension(:), intent(in) :: s
    character(len=len(s)), dimension(size(s)) :: echo_ch
    echo_ch = s
  end function echo_ch

  logical function check_ch(v)
    character(len=*), dimension(:), intent(in) :: v
    check_ch = all(echo_ch(v) == v)
  end function check_ch
end module m_rk_ch
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["rank_char_fwd.f90"]
    assert "f2c::rank(" in cpp
    assert "char_array_pack" in cpp
    assert "f2c::array<f2c::fstring<0>, 1, f2c::abi>::from_strides(" in cpp
