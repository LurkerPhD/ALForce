! gap_param_2d_section_descriptor_shape.f90
! Source: benchmark/035-dftbplus/dftbplus/test/src/dftbp/api/testers/test_extpot.f90 (lines 124, 135)
! Sibling: benchmark/035-dftbplus/dftbplus/test/src/dftbp/api/testers/test_extpot2.f90 (lines 152, 161)
! Root cause: passing a non-definable (PARAMETER) rank-2 array section
!   ext(1:3, :) to an assumed-shape dummy coords(:,:) makes _call_slot.py wrap
!   the actual in f2c::value_of(ext({1, 3}, f2c::sec::all)).
!   f2c::value_of(const arrs_section<T, R>&) / (_ew_sec<T, R>&) calls to_arr(),
!   which returns a FLAT rank-1 arr<T, 1> of length 6.
!   The descriptor builder then queries elem_extent_of(_f2c_arg_0_array, 0) (=6)
!   and elem_extent_of(_f2c_arg_0_array, 1) (out-of-bounds read of _dims[1],
!   hitting _lb[0]=1), passing shape (6, 1) instead of (3, 2).
!   In test_extpot, both getPointChargePotential and getElStatPotential saw
!   nAtomMm/nPoints = 1 instead of 2, dropping the second external charge and
!   leaving column 2 of extChargeGrads uninitialized.
!
! Fortran:   PASS (all 4 configs compile and run with empty stderr, prints PASS)
! alforce:   FAIL (callee receives shape (6, 1) instead of (3, 2))

module m_param_sec_desc
  implicit none
  integer, parameter :: dp = kind(1.0d0)
contains
  subroutine check_coords(coords, n1, n2, ok)
    real(dp), intent(in) :: coords(:,:)
    integer, intent(out) :: n1, n2
    logical, intent(out) :: ok
    real(dp), parameter :: expected(3, 2) = reshape([ &
        1.0_dp, 2.0_dp, 3.0_dp, &
        4.0_dp, 5.0_dp, 6.0_dp ], [3, 2])
    integer :: i, j

    n1 = size(coords, 1)
    n2 = size(coords, 2)
    ok = (n1 == 3 .and. n2 == 2)
    if (ok) then
      do j = 1, 2
        do i = 1, 3
          if (abs(coords(i, j) - expected(i, j)) > 1.0e-12_dp) ok = .false.
        end do
      end do
    end if
  end subroutine check_coords
end module m_param_sec_desc

program gap_param_2d_section_descriptor_shape
  use m_param_sec_desc
  implicit none
  real(dp), parameter :: ext(4, 2) = reshape([ &
      1.0_dp, 2.0_dp, 3.0_dp, 100.0_dp, &
      4.0_dp, 5.0_dp, 6.0_dp, 200.0_dp ], [4, 2])
  integer :: n1, n2
  logical :: ok

  call check_coords(ext(1:3, :), n1, n2, ok)
  if (ok) then
    print *, 'PASS', n1, n2
  else
    print *, 'FAIL', n1, n2
  end if
end program gap_param_2d_section_descriptor_shape
