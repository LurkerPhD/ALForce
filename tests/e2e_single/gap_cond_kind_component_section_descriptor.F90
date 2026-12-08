! gap_cond_kind_component_section_descriptor.F90
! Source: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_oo_module.f90
!         (initialize_1d_auto_knots L1068, initialize_2d_auto_knots, etc.)
!         and src/bspline_kinds_module.F90 (#ifdef REAL32 / #elif REAL64 / #else wp)
! Failure: BUILD_FAIL
! Root cause: When a kind parameter (wp) is defined conditionally under
!   #ifdef REAL32 / #elif REAL64 / #else, passing a derived-type component
!   array section (me%bcoef(:, 1) or h2%bcoef(:, :, 1)) of real(wp) to an
!   assumed-shape dummy argument emits an unguarded
!   f2c::array<f2c_r4, Rank, f2c::abi>::from_strides(...) instead of matching
!   the active conditional kind branch (f2c_r8 / double under #elif REAL64 and
!   #else), causing g++ BUILD_FAIL:
!   no matching function for call to fortran_array<float, Rank>::from_strides(double*, ...).
!   (Plain non-component real(wp) array sections properly emit guarded arms.)
! Fortran: PASS (gfortran/ifort x i4/i8)
! alforce: FAIL (CPP_BUILD_FAIL)

module gap_ck_kinds_m
  use, intrinsic :: iso_fortran_env
  implicit none
#ifdef REAL32
  integer, parameter :: wp = real32
#elif REAL64
  integer, parameter :: wp = real64
#else
  integer, parameter :: wp = real64
#endif
end module gap_ck_kinds_m

module gap_ck_sub_m
  use gap_ck_kinds_m
  implicit none

  type :: holder_1d
    real(wp), allocatable :: bcoef(:,:)
  end type holder_1d

  type :: holder_2d
    real(wp), allocatable :: bcoef(:,:,:)
  end type holder_2d

contains

  subroutine fill_1d(b)
    real(wp), intent(inout) :: b(:)
    b(1) = 1.0_wp + 1.0e-12_wp
    b(2) = 2.0_wp + 2.0e-12_wp
  end subroutine fill_1d

  subroutine fill_2d(b)
    real(wp), intent(inout) :: b(:,:)
    b(1, 1) = 3.0_wp + 3.0e-12_wp
    b(2, 1) = 4.0_wp + 4.0e-12_wp
  end subroutine fill_2d

  subroutine init_1d(me)
    class(holder_1d), intent(inout) :: me
    allocate(me%bcoef(2, 1))
    me%bcoef = 0.0_wp
    call fill_1d(me%bcoef(:, 1))
  end subroutine init_1d

  subroutine init_2d(me)
    type(holder_2d), intent(inout) :: me
    allocate(me%bcoef(2, 1, 1))
    me%bcoef = 0.0_wp
    call fill_2d(me%bcoef(:, :, 1))
  end subroutine init_2d

end module gap_ck_sub_m

program gap_cond_kind_component_section_descriptor
  use gap_ck_kinds_m
  use gap_ck_sub_m
  implicit none
  type(holder_1d) :: h1
  type(holder_2d) :: h2
  logical :: ok1, ok2

  call init_1d(h1)
  call init_2d(h2)

  ok1 = abs(h1%bcoef(1, 1) - (1.0_wp + 1.0e-12_wp)) < 1.0e-14_wp .and. &
        abs(h1%bcoef(2, 1) - (2.0_wp + 2.0e-12_wp)) < 1.0e-14_wp
  ok2 = abs(h2%bcoef(1, 1, 1) - (3.0_wp + 3.0e-12_wp)) < 1.0e-14_wp .and. &
        abs(h2%bcoef(2, 1, 1) - (4.0_wp + 4.0e-12_wp)) < 1.0e-14_wp

  if (ok1 .and. ok2) then
    print *, 'PASS'
  else
    print *, 'FAIL', h1%bcoef(1, 1), h1%bcoef(2, 1), h2%bcoef(1, 1, 1), h2%bcoef(2, 1, 1)
    stop 1
  end if
end program gap_cond_kind_component_section_descriptor
