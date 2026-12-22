! Provenance: build_dftbplus/curr/cpp_candidates/src/dftbp/dftb/sparse2dense.cpp
! (lines 328, 891, 1100, 1101, 1129, 1136, 1474, 1575), converted from
! build_dftbplus/origin_release/build/src/dftbp/dftb/sparse2dense.f90
! (unpackHShelical_cmplx, packHShelical_cmplx, packHPauli_cmplx,
! getUnpackedOverlapPrime_kpts).
!
! Root cause: in src/alforce/runtime/array_v2.h, _to_arr_scalar_ok excludes
! _is_arrs_section_v<A> (which matches all arrs_section<T, R>), while
! arrs_section's own scalar operators (+, -, *, /) are constrained by
! std::is_arithmetic_v<S>, which is false for f2c_c8/f2c_c16. As a result,
! multiplying a complex(dp) scalar with a real(dp) or complex(dp) array
! section fails overload resolution in g++.
program gap_complex_scalar_arrs_section_mul
  implicit none
  integer, parameter :: dp = kind(1.0d0)
  integer :: m, n1, n2
  complex(dp) :: phase
  complex(dp) :: sq_r(3, 3), sq_c(3, 3), sq_3(3, 3)
  complex(dp) :: exp_r, exp_c, exp_3
  logical :: ok

  m = 3
  n1 = 2
  n2 = 2
  phase = cmplx(2.0_dp, -3.0_dp, dp)
  sq_r = cmplx(1.0_dp, 1.0_dp, dp)
  sq_c = cmplx(0.0_dp, 0.0_dp, dp)
  sq_3 = cmplx(0.0_dp, 0.0_dp, dp)

  call run_case(m, n1, n2, phase, sq_r, sq_c, sq_3)

  ok = .true.
  ! tmp_r(1,1)=1, tmp_r(2,1)=2, tmp_r(1,2)=3, tmp_r(2,2)=4
  exp_r = cmplx(1.0_dp, 1.0_dp, dp) + phase * 4.0_dp
  if (sq_r(1, 1) /= cmplx(1.0_dp, 1.0_dp, dp) + phase * 1.0_dp) ok = .false.
  if (sq_r(2, 1) /= cmplx(1.0_dp, 1.0_dp, dp) + phase * 2.0_dp) ok = .false.
  if (sq_r(1, 2) /= cmplx(1.0_dp, 1.0_dp, dp) + phase * 3.0_dp) ok = .false.
  if (sq_r(2, 2) /= exp_r) ok = .false.

  ! tmp_c(1,1)=(1,1), tmp_c(2,1)=(2,-1), tmp_c(1,2)=(0,3), tmp_c(2,2)=(-2,1)
  exp_c = phase * cmplx(-2.0_dp, 1.0_dp, dp)
  if (sq_c(1, 1) /= phase * cmplx(1.0_dp, 1.0_dp, dp)) ok = .false.
  if (sq_c(2, 1) /= phase * cmplx(2.0_dp, -1.0_dp, dp)) ok = .false.
  if (sq_c(1, 2) /= phase * cmplx(0.0_dp, 3.0_dp, dp)) ok = .false.
  if (sq_c(2, 2) /= exp_c) ok = .false.

  ! arr3(i, j, 2) = 10*2 + i + 2*j
  exp_3 = 26.0_dp * phase
  if (sq_3(1, 1) /= 23.0_dp * phase) ok = .false.
  if (sq_3(2, 1) /= 24.0_dp * phase) ok = .false.
  if (sq_3(1, 2) /= 25.0_dp * phase) ok = .false.
  if (sq_3(2, 2) /= exp_3) ok = .false.

  ! Untouched entries remain unchanged
  if (sq_r(3, 3) /= cmplx(1.0_dp, 1.0_dp, dp)) ok = .false.
  if (sq_c(3, 3) /= cmplx(0.0_dp, 0.0_dp, dp)) ok = .false.
  if (sq_3(3, 3) /= cmplx(0.0_dp, 0.0_dp, dp)) ok = .false.

  if (ok) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    print *, 'sq_r(2,2)=', sq_r(2, 2), ' exp=', exp_r
    print *, 'sq_c(2,2)=', sq_c(2, 2), ' exp=', exp_c
    print *, 'sq_3(2,2)=', sq_3(2, 2), ' exp=', exp_3
    stop 1
  end if

contains

  subroutine run_case(m, n1, n2, phase, sq_r, sq_c, sq_3)
    integer, intent(in) :: m, n1, n2
    complex(dp), intent(in) :: phase
    complex(dp), intent(inout) :: sq_r(:, :), sq_c(:, :), sq_3(:, :)
    real(dp) :: tmp_r(m, m), arr3(m, m, 2)
    complex(dp) :: tmp_c(m, m)
    integer :: i, j, k

    tmp_r = 0.0_dp
    tmp_r(1, 1) = 1.0_dp
    tmp_r(2, 1) = 2.0_dp
    tmp_r(1, 2) = 3.0_dp
    tmp_r(2, 2) = 4.0_dp

    tmp_c = cmplx(0.0_dp, 0.0_dp, dp)
    tmp_c(1, 1) = cmplx(1.0_dp, 1.0_dp, dp)
    tmp_c(2, 1) = cmplx(2.0_dp, -1.0_dp, dp)
    tmp_c(1, 2) = cmplx(0.0_dp, 3.0_dp, dp)
    tmp_c(2, 2) = cmplx(-2.0_dp, 1.0_dp, dp)

    arr3 = 0.0_dp
    do k = 1, 2
      do j = 1, m
        do i = 1, m
          arr3(i, j, k) = real(10 * k + i + 2 * j, dp)
        end do
      end do
    end do

    ! 1) complex scalar * real 2D section (sparse2dense.cpp:328)
    sq_r(1:n2, 1:n1) = sq_r(1:n2, 1:n1) + phase * tmp_r(:n2, :n1)

    ! 2) complex scalar * complex 2D section (sparse2dense.cpp:891,1100,1129,1136,1474)
    sq_c(1:n2, 1:n1) = sq_c(1:n2, 1:n1) + phase * tmp_c(:n2, :n1)

    ! 3) real 2D section of 3D array * complex scalar (sparse2dense.cpp:1575)
    sq_3(1:n2, 1:n1) = sq_3(1:n2, 1:n1) + arr3(1:n2, 1:n1, 2) * phase
  end subroutine run_case

end program gap_complex_scalar_arrs_section_mul
