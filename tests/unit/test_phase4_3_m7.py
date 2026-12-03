"""Post-implementation unit tests for Phase 4.3 M7 fixes."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _lower_fortran(
    tmp_path: Path,
    stem: str,
    source: str,
    *,
    int_width: int = 4,
) -> tuple[str, str]:
    src = tmp_path / f"{stem}.f90"
    src.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": stem, "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    ctx = PassContext.from_config(
        {
            "int_width": int_width,
            "real_width": int_width,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        }
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, f"pipeline failed for {stem}: {res.diagnostics.errors()}"
    assert ctx._emitted and str(src) in ctx._emitted
    emitted = ctx._emitted[str(src)]
    return emitted.get("h", ""), emitted["cpp"]


def test_optional_array_actual_descriptor_hoisted(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "opt_arr_desc",
        """\
module m
  implicit none
contains
  subroutine sub(b)
    real, optional, dimension(:), intent(in) :: b
    if (present(b)) then
      if (size(b) /= 2) stop 1
    end if
  end subroutine
end module
program p
  use m
  real, target :: a(2) = [1.0, 2.0]
  real, pointer :: bp(:)
  bp => a
  call sub(bp)
end program
""",
    )
    assert "_f2c_arg_0_descriptor = {};" in cpp
    assert "_f2c_arg_0_descriptor = f2c::array<" in cpp
    assert "auto _f2c_arg_0_descriptor" not in cpp


def test_poly_array_clone_before_lhs_finalize(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "poly_clone_fin",
        """\
module m
  implicit none
  type :: base
    integer :: x = 0
  contains
    final :: fin_arr
  end type
contains
  subroutine fin_arr(self)
    type(base), intent(inout) :: self(:)
  end subroutine
  function make_poly() result(r)
    class(*), allocatable :: r(:)
    r = [1, 2, 3]
  end function
end module
program p
  use m
  class(base), allocatable :: a(:), b(:)
  class(*), allocatable :: u(:)
  a = [base(1), base(2)]
  b = a
  a = b
  u = make_poly()
  u = make_poly()
end program
""",
        int_width=8,
    )
    assert ".clone()" in cpp
    assert ".deallocate();" in cpp


def test_defined_operator_entry_specific_dispatch(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "op_entry_dispatch",
        """\
module m
  implicit none
  type :: x
    real :: v
  end type
  type :: y
    real :: v
  end type
  type :: z
    real :: v
  end type
  interface operator(//)
    module procedure a_op_b, b_op_a
  end interface
contains
  function a_op_b(a, b)
    type(x), intent(in) :: a
    type(y), intent(in) :: b
    type(z) :: a_op_b, b_op_a
    a_op_b%v = a%v + b%v
    return
  entry b_op_a(b, a)
    b_op_a%v = a%v - b%v
  end function
end module
program p
  use m
  type(x) :: xv = x(5.0)
  type(y) :: yv = y(2.0)
  type(z) :: zv
  zv = yv // xv
end program
""",
    )
    assert "F2C_ABI_MODULE(m, b_op_a)" in cpp


def test_module_cray_pointer_use_export(tmp_path: Path) -> None:
    h, cpp = _lower_fortran(
        tmp_path,
        "cray_mod_use",
        """\
module foo
  implicit none
  real :: a
  pointer(c_a, a)
end module
program p
  use foo
  real :: z
  c_a = loc(z)
  a = 42.0
end program
""",
        int_width=4,
    )
    assert "extern f2c_i8 F2C_ABI_MODULE(foo, c_a);" in h
    assert "f2c_i8 F2C_ABI_MODULE(foo, c_a)" in cpp
    assert "static_cast<uintptr_t>(F2C_ABI_MODULE(foo, c_a))" in cpp


def test_generic_extends_intrinsic_and_conditional_kind_tbp(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "gen_intr_cond_kind",
        """\
module m
  use, intrinsic :: iso_fortran_env, only: int8, int32
  implicit none
#ifdef INT8
  integer, parameter :: IK = int8
#else
  integer, parameter :: IK = int32
#endif
  type :: csr
    integer, pointer :: colm(:) => null()
  end type
  interface size
    module procedure csr_size
  end interface
  type :: holder
  contains
    procedure :: info_i => holder_info
    generic :: info => info_i
  end type
contains
  pure function csr_size(s)
    integer :: csr_size
    type(csr), intent(in) :: s
    csr_size = 0
  end function
  subroutine attach(s, val)
    type(csr), intent(in) :: s
    real, intent(in) :: val(size(s%colm))
  end subroutine
  subroutine holder_info(me, var_type)
    class(holder), intent(inout) :: me
    integer(IK), intent(out) :: var_type
    var_type = 7
  end subroutine
end module
program p
  use m
  use, intrinsic :: iso_fortran_env, only: int32
  type(holder) :: h
  integer(int32) :: vt
  call h%info(var_type=vt)
end program
""",
        int_width=4,
    )
    assert "holder_info" in cpp
    assert "f2c::size" in cpp


def test_loc_scalar_dummy_and_ptr_func_deref(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "loc_ptr_func",
        """\
module m
  implicit none
contains
  function pf(x) result(p)
    integer, target :: x
    integer, pointer :: p
    p => x
  end function
  subroutine chk(a)
    integer, optional :: a
    integer(8) :: addr
    addr = loc(a)
  end subroutine
end module
program p
  use m
  integer, target :: v = 3
  integer :: y
  y = pf(v) + 1
  call chk(v)
  call chk()
end program
""",
        int_width=8,
    )
    assert "f2c::loc" in cpp
    assert "pf" in cpp
