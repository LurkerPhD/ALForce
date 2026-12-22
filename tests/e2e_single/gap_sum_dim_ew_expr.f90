! gap_sum_dim_ew_expr.f90
! Provenance: benchmark/035-dftbplus/dftbplus/src/dftbp/dftbplus/main.F90 (lines 7760-7803, getExtFieldStress)
! Failure:    BUILD_FAIL — no matching function for call to
!             'sum(f2c::_ew_bin<f2c::fortran_array<double, 3>::slice_view<1>::_ew_leaf_t,
!             f2c::fortran_array<double, 3>::slice_view<1>::_ew_leaf_t, 1>, int)'
! Root cause: f2c::sum(expr, dim) in F2C_VALUE_REDUCTION (runtime/array_intrinsics_v2.h)
!             requires array_like_rank1 or is_array_section, rejecting lazy _ew_bin
!             expression trees produced by subtracting rank-1 slice_view descriptors.
! Fortran:    PASS (all 4 configs: gfortran/ifort x i4/i8)
! alforce:    FAIL (BUILD_FAIL)
program gap_sum_dim_ew_expr
  implicit none
  integer, parameter :: wp = selected_real_kind(15)
  real(wp), allocatable :: q0(:,:,:), qout(:,:,:)
  real(wp) :: res(2)
  integer :: i, j

  allocate(q0(3, 2, 1), qout(3, 2, 1))
  do j = 1, 2
    do i = 1, 3
      q0(i, j, 1) = real(i * 10 + j, wp)
      qout(i, j, 1) = real(i * 4 - j, wp)
    end do
  end do

  call compute_diff_sum(q0, qout, res)

  if (abs(res(1) - 42.0_wp) < 1.0e-12_wp .and. &
      abs(res(2) - 48.0_wp) < 1.0e-12_wp) then
    print '(A,2F8.2)', 'PASS ', res(1), res(2)
  else
    print '(A,2F8.2)', 'FAIL ', res(1), res(2)
    stop 1
  end if

contains

  subroutine compute_diff_sum(a, b, s)
    real(wp), intent(in) :: a(:,:,:), b(:,:,:)
    real(wp), intent(out) :: s(2)
    integer :: ia

    do ia = 1, 2
      s(ia) = sum(a(:, ia, 1) - b(:, ia, 1), dim=1)
    end do
  end subroutine compute_diff_sum

end program gap_sum_dim_ew_expr
