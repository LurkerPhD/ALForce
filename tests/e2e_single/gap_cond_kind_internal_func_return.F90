! gap_cond_kind_internal_func_return.F90
! Source: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_sub_module.f90
!         (linear_root L2193, quadratic_roots L2207, bernstein_roots L2235,
!          and scalar siblings pow2/newton; test/bspline_test.f90 f1..f6)
!         and src/bspline_kinds_module.F90 (#ifdef REAL32 / #elif REAL64 / #else wp)
! Failure: BUILD_FAIL
! Root cause: In lower_bound_internal_lambdas (src/alforce/lowering/bound_proc.py),
!   CppLambda is constructed with return_type=fn.return_type (hardcoded to the first
!   conditional branch, f2c::array<f2c_r4, 1, f2c::abi> or f2c_r4) and discards
!   fn.guarded_return_type. Under #elif REAL64 / #else (wp = real64), an internal
!   CONTAINS function returning an allocatable real(wp) array fails to compile
!   (could not convert 'ur' from 'fortran_array<double,...>' to 'fortran_array<float,...>'),
!   while an internal function returning scalar real(wp) (non-recursive or recursive)
!   silently truncates its return value to f2c_r4 (float).
! Fortran: PASS (gfortran/ifort x i4/i8)
! alforce: FAIL (CPP_BUILD_FAIL)

module gap_ck_ifr_kinds_m
  use, intrinsic :: iso_fortran_env
  implicit none
#ifdef REAL32
  integer, parameter :: wp = real32
#elif REAL64
  integer, parameter :: wp = real64
#else
  integer, parameter :: wp = real64
#endif
end module gap_ck_ifr_kinds_m

module gap_ck_ifr_sub_m
  use gap_ck_ifr_kinds_m
  implicit none
contains

  subroutine run_internal_checks(p, r_out, s_out, rec_out)
    real(wp), intent(in) :: p(0:1)
    real(wp), allocatable, intent(out) :: r_out(:)
    real(wp), intent(out) :: s_out
    real(wp), intent(out) :: rec_out

    r_out = linear_root()
    s_out = add_tiny(1.0_wp)
    rec_out = rec_accum(2, 1.0_wp + 1.0e-12_wp)

  contains

    pure function linear_root() result(ur)
      real(wp), dimension(:), allocatable :: ur
      if (p(1) /= 0.0_wp) then
        ur = [-p(0) / p(1)]
      else
        allocate(ur(0))
      end if
    end function linear_root

    pure function add_tiny(x) result(y)
      real(wp), intent(in) :: x
      real(wp) :: y
      y = x + 1.0e-12_wp
    end function add_tiny

    recursive function rec_accum(k, x) result(s)
      integer, intent(in) :: k
      real(wp), intent(in) :: x
      real(wp) :: s
      if (k <= 0) then
        s = 0.0_wp
      else
        s = x + rec_accum(k - 1, x)
      end if
    end function rec_accum

  end subroutine run_internal_checks

end module gap_ck_ifr_sub_m

program gap_cond_kind_internal_func_return
  use gap_ck_ifr_kinds_m
  use gap_ck_ifr_sub_m
  implicit none
  real(wp) :: p(0:1), s_val, rec_val, expected_r, expected_s, expected_rec
  real(wp), allocatable :: roots(:)
  logical :: ok_arr, ok_scalar, ok_rec

  expected_r = 1.0_wp + 1.0e-12_wp
  expected_s = 1.0_wp + 1.0e-12_wp
  expected_rec = 2.0_wp + 2.0e-12_wp
  p(0) = -expected_r
  p(1) = 1.0_wp

  call run_internal_checks(p, roots, s_val, rec_val)

  ok_arr = allocated(roots) .and. size(roots) == 1
  if (ok_arr) ok_arr = abs(roots(1) - expected_r) < 1.0e-14_wp
  ok_scalar = abs(s_val - expected_s) < 1.0e-14_wp
  ok_rec = abs(rec_val - expected_rec) < 1.0e-14_wp

  if (ok_arr .and. ok_scalar .and. ok_rec) then
    print *, 'PASS'
  else
    print *, 'FAIL', ok_arr, ok_scalar, ok_rec, s_val, rec_val
    stop 1
  end if
end program gap_cond_kind_internal_func_return
