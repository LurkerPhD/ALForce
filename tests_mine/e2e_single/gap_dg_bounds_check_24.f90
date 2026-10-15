! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / bounds_check_24.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): could not convert ‘0’ from ‘int’ to
! ‘f2c::array<int, 1, f2c::ext<2, 1>, f2c::own>’ {aka ‘f2c::farrs<int, 2,
! 1>’}
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-additional-options "-fcheck=bounds -fdump-tree-original" }
!
! PR fortran/113471 - wrong array bounds check

program pr113471
  implicit none
  type t
     integer, dimension(2) :: c1 = 0
  end type t
  type(t) :: cc(7), bb(7)
  integer :: kk = 1

  ! no bounds check (can be determined at compile time):
  call foo (cc(7)% c1)

  ! bounds check involving kk, but no "outside of expected range"
  call foo (bb(kk)% c1)

contains
  subroutine foo (c)
    integer, intent(in) :: c(:)
  end
end

! { dg-final { scan-tree-dump-times "below lower bound" 2 "original" } }
! { dg-final { scan-tree-dump-times "above upper bound" 2 "original" } }
! { dg-final { scan-tree-dump-not "outside of expected range" "original" } }
