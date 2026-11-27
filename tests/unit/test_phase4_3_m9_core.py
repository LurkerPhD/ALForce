"""Post-implementation unit tests for Phase 4.3 M9 and core Path A fixes."""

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
    real_width: int | None = None,
) -> tuple[str, str]:
    src = tmp_path / f"{stem}.f90"
    src.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": stem, "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    eff_rw = int_width if real_width is None else real_width
    ctx = PassContext.from_config(
        {
            "int_width": int_width,
            "real_width": eff_rw,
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


def test_equiv_kind_suffix_and_derived_default_init(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "equiv_dt",
        """\
program p
  implicit none
  call sub()
contains
  subroutine sub()
    type :: t1
      sequence
      character(3) :: chr
      integer :: i = 1
      integer :: j
    end type
    type :: t2
      sequence
      character(3) :: chr = "wxy"
      integer :: i = 1
      integer :: j = 4
    end type
    type(t1) :: a1
    type(t2) :: a2
    equivalence(a1, a2)
    real(4) :: b
    real(4) :: arr(2)
    equivalence(b, arr(2))
    data b /3.0_4/, arr(1) /1.0_4/
    if (a1%chr /= "wxy") stop 1
  end subroutine
end program
""",
    )
    assert '._ptr->chr = "wxy"' in cpp
    assert "3.0f" in cpp
    assert "3.04" not in cpp


def test_pure_formal_proc_generic_resolution(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "pure_formal",
        """\
module a
  implicit none
  interface new
    pure module subroutine b(x, f)
      integer, intent(inout) :: x
      interface
        pure function f(y) result(r)
          real, intent(in) :: y
          real :: r
        end function
      end interface
    end subroutine
  end interface
end module
submodule(a) a_b
contains
  module procedure b
    x = int(f(real(x)))
  end procedure
end submodule
program test
  use a
  integer :: x = 16
  call new(x, g)
contains
  pure function g(y) result(r)
    real, intent(in) :: y
    real :: r
    r = sqrt(y)
  end function
end program
""",
    )
    assert "F2C_ABI_MODULE(a, b)" in cpp
    assert "new_(" not in cpp


def test_dummy_proc_allocatable_array_result(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "dummy_arr_res",
        """\
module t
  implicit none
contains
  subroutine sol(cost)
    interface
      function cost(p) result(y)
        double precision, dimension(:) :: p
        double precision, dimension(:), allocatable :: y
      end function
    end interface
    if (any(cost([1d0, 2d0]) /= [2d0, 4d0])) stop 1
  end subroutine
end module
program main
  use t
end program
""",
    )
    assert "-> f2c::array<f2c_r8, 1, f2c::abi>" in cpp
    assert "f2c::scalar_ptr<f2c_r8>" not in cpp


def test_char_ptr_init_and_struct_fixed_view(tmp_path: Path) -> None:
    h, cpp = _lower_fortran(
        tmp_path,
        "char_ptr_inits",
        """\
module m
  implicit none
  character(len=3), target :: mt = "abc"
  character(:), pointer :: mp => mt
end module
program p
  use m
  type :: holder
    character, pointer :: a
  end type
  type(holder) :: x
  character, target :: lc = "c"
  character(:), pointer :: lp => mt
  data x%a /lc/
  if (x%a /= "c") stop 1
  if (lp /= "abc") stop 2
  if (mp /= "abc") stop 3
end program
""",
    )
    assert "f2c::fstring_view a = f2c::fstring_view::fixed(1);" in h
    assert ".bind_to(" in cpp
    assert ".bind_address(lc)" in cpp


def test_local_derived_nonmodule_ptr_comp_init(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "local_ptr_comp",
        """\
program p
  implicit none
  integer, target :: i0 = 2
  type :: t
    integer, pointer :: dpc => i0
  end type
  type(t), save :: u
  u%dpc = 6
  if (i0 /= 6) stop 1
end program
""",
    )
    assert "u.dpc = &(i0)" in cpp


def test_select_type_keyword_scope_and_explicit_kind(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "sel_type_kind",
        """\
module outer_m
  implicit none
  type :: foo
    integer :: i
  end type
contains
  subroutine chk(this)
    class(*), intent(in) :: this
    select type (this)
    type is (real(4))
      continue
    end select
  end subroutine
end module
program p
  use outer_m
  call inner()
contains
  subroutine inner()
    type :: foo
      real :: r
    end type
    class(*), allocatable :: x
    allocate(x, source=foo(1.5))
    select type (x)
    type is (foo)
      if (x%r < 1.0) stop 1
    end select
  end subroutine
end program
""",
        int_width=8,
        real_width=8,
    )
    assert "poly_type_is(_f2c_dynsel_1, f2c::poly_tag_scalar<f2c_r4, f2c::poly_real, 4>(), 4)" in cpp
    assert "this_" in cpp
    assert "foo_inner" in cpp


def test_select_rank_scalar_ptr_derived_and_i8_where_temp(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "rank_and_where",
        """\
module m
  implicit none
  type :: pair
    integer :: i
    logical :: l
  end type
  interface assignment(=)
    module procedure l_to_p
  end interface
contains
  elemental subroutine l_to_p(a, b)
    type(pair), intent(inout) :: a
    logical, intent(in) :: b
    a%l = b
  end subroutine
  subroutine srank(w)
    type(pair), dimension(..), allocatable :: w
    select rank (x => w)
    rank default
      if (rank(x) /= 0) stop 1
    end select
  end subroutine
  subroutine wtest()
    type(pair) :: t(2)
    logical :: msk(2) = [.true., .false.]
    t = [pair(1, .true.), pair(2, .false.)]
    where (msk)
      t = t(1:2)%l
    end where
    where (.not. msk)
      t = .false.
    end where
  end subroutine
end module
program p
  use m
  type(pair), allocatable :: u
  allocate(u)
  call srank(u)
end program
""",
        int_width=8,
        real_width=8,
    )
    assert "from_scalar(_f2c_arg_0_array.data())" in cpp
    assert "f2c::array<f2c_l8, 1> _f2c_wtmp_" in cpp
    assert "f2c_l8 _f2c_wrhs_" in cpp


def test_select_type_with_iso_c_binding_layout(tmp_path: Path) -> None:
    _h, cpp = _lower_fortran(
        tmp_path,
        "sel_cptr",
        """\
program p
  use, intrinsic :: iso_c_binding, only: c_ptr
  implicit none
  type :: box
    type(c_ptr) :: ptr
  end type
  class(*), allocatable :: a
  allocate(a, source=1)
  select type (a)
  type is (box)
    continue
  type is (integer)
    if (a /= 1) stop 1
  end select
end program
""",
    )
    assert "poly_type_is" in cpp
