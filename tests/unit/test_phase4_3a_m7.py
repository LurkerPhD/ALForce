"""Post-implementation unit tests for Phase 4.3a-1 (M7 polymorphic, TBP, pointer, TYPE(*))."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _lower_fortran(tmp_path: Path, stem: str, source: str, *, int_width: int = 4) -> str:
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
    return ctx._emitted[str(src)]["cpp"]


def test_tbp_pass_arg_and_dotted_operator(tmp_path: Path) -> None:
    cpp = _lower_fortran(
        tmp_path,
        "tbp_dotted",
        """\
module m
  implicit none
  type :: box
    integer :: v = 1
  contains
    procedure, pass(me) :: has_tag
    generic :: operator(.hastag.) => has_tag
  end type
contains
  logical function has_tag(k, me)
    integer, intent(in) :: k
    class(box), intent(in) :: me
    has_tag = (me%v == k)
  end function
end module
program p
  use m
  type(box) :: b
  logical :: ok
  ok = 1 .hastag. b
  if (.not. ok) stop 1
end program
""",
    )
    assert "has_tag" in cpp
    assert "Unknown" not in cpp


def test_public_operator_concat_visibility(tmp_path: Path) -> None:
    cpp = _lower_fortran(
        tmp_path,
        "pub_concat",
        """\
module m
  implicit none
  private
  type, public :: t
    character(len=4) :: s = 'abcd'
  end type
  public :: operator(//)
  interface operator(//)
    module procedure cat_ts
  end interface
contains
  function cat_ts(a, b) result(r)
    type(t), intent(in) :: a
    character(len=*), intent(in) :: b
    character(len=len_trim(a%s)+len(b)) :: r
    r = trim(a%s) // b
  end function
end module
program p
  use m, only : t, operator(//)
  type(t) :: x
  if ((x // 'e') /= 'abcde') stop 1
end program
""",
    )
    assert "cat_ts" in cpp


def test_tbp_generic_keyword_order_and_zero_arg(tmp_path: Path) -> None:
    cpp = _lower_fortran(
        tmp_path,
        "tbp_kw",
        """\
module m
  implicit none
  type :: acc
    integer :: n = 0
  contains
    procedure :: tick0
    procedure :: store_kxs
    generic :: store => tick0, store_kxs
  end type
contains
  subroutine tick0(this)
    class(acc), intent(inout) :: this
    this%n = this%n + 1
  end subroutine
  subroutine store_kxs(this, k, x, s)
    class(acc), intent(inout) :: this
    integer, intent(in) :: k, x
    character(len=*), intent(in) :: s
    this%n = this%n + k + x + len(s)
  end subroutine
end module
program p
  use m
  type(acc) :: a
  call a%store()
  call a%store(s='abc', k=2, x=7)
  if (a%n /= 13) stop 1
end program
""",
    )
    assert "tick0" in cpp
    assert "store_kxs" in cpp


def test_proc_ptr_typed_decl_and_indirect_call(tmp_path: Path) -> None:
    cpp = _lower_fortran(
        tmp_path,
        "proc_ptr_typed",
        """\
module m
contains
  real function f1(i)
    integer, intent(in) :: i
    f1 = real(i + 7)
  end function
  subroutine run_pp(fn)
    procedure(real), pointer :: fn
    if (fn(0) /= 7.0) stop 1
  end subroutine
end module
program p
  use m
  procedure(real), pointer :: fp => null()
  fp => f1
  call run_pp(fp)
end program
""",
    )
    assert "reinterpret_cast<" in cpp
    assert "void* fp" in cpp or "void* fp_;" in cpp or "fp =" in cpp


def test_intent_in_pointer_and_target_actual(tmp_path: Path) -> None:
    cpp = _lower_fortran(
        tmp_path,
        "ptr_intent_in",
        """\
program p
  implicit none
  integer, target :: a
  integer, target :: arr(3) = [1, 2, 3]
  a = 5
  call set_s(a)
  call set_a(arr)
  if (a /= 42 .or. arr(2) /= 9) stop 1
contains
  subroutine set_s(ptr)
    integer, pointer, intent(in) :: ptr
    ptr = 42
  end subroutine
  subroutine set_a(aptr)
    integer, pointer, intent(in) :: aptr(:)
    aptr(2) = 9
  end subroutine
end program
""",
    )
    assert "ptr_array_view" in cpp
    assert "scalar_ptr" in cpp


def test_assumed_type_and_assumed_rank_alloc_intent_out(tmp_path: Path) -> None:
    cpp = _lower_fortran(
        tmp_path,
        "assumed_type_ar",
        """\
module m
  implicit none
contains
  subroutine csub(x) bind(c)
    type(*), dimension(..) :: x
    if (rank(x) /= 1) stop 1
  end subroutine
  subroutine fsub(x)
    type(*), dimension(..) :: x
    call csub(x)
  end subroutine
  subroutine bar(a1, p, a2)
    logical, intent(in) :: a1, a2
    class(*), allocatable, intent(out) :: p(..)
    if (allocated(p)) stop 2
    if (.not. (a1 .and. a2)) stop 3
  end subroutine
end module
program main
  use m
  double precision :: buf(4)
  class(*), allocatable :: c
  call fsub(buf)
  c = 3
  call bar(allocated(c), c, allocated(c))
  if (allocated(c)) stop 4
end program
""",
    )
    assert "poly_scalar_assoc" in cpp
    assert "poly_scalar_sync" in cpp
    assert "poly_array<0>" in cpp


def test_caller_char_result_assumed_shape_explicit_lbound(tmp_path: Path) -> None:
    cpp = _lower_fortran(
        tmp_path,
        "char_res_lb",
        """\
program main
  implicit none
  integer :: a(100:104)
  a = [5, 6, 7, 8, 9]
  call chk(f(a), 16)
contains
  function f(arr)
    integer, dimension(10:) :: arr
    character(len=arr(11) + arr(10)) :: f
    f = ''
  end function
  subroutine chk(s, n)
    character(len=*), intent(in) :: s
    integer, intent(in) :: n
    if (len(s) /= n) stop 1
  end subroutine
end program
""",
        int_width=8,
    )
    assert "arr.set_lbound(0, static_cast<int>(10))" in cpp
    assert "f2c::char_length(arr(11) + arr(10))" in cpp


def test_char_result_negative_spec_len_clamped_to_zero(tmp_path: Path) -> None:
    cpp = _lower_fortran(
        tmp_path,
        "char_res_neg_len",
        """\
program main
  implicit none
  if (len(f(-5)) /= 0) stop 1
contains
  function f(n)
    integer, intent(in) :: n
    character(len=n) :: f
    f = ''
  end function
end program
""",
        int_width=8,
    )
    assert "f2c::char_length(n)" in cpp
