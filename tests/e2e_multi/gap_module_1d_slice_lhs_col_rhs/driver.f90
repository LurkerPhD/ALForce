! gap_module_1d_slice_lhs_col_rhs — native Fortran entry point.  Calls the
! converted subroutine (which writes into the module array STRESS via a
! full-slice assignment from a 2D local-array column section) and prints a
! self-checking PASS line.  The C++ executable never links because sub.cpp
! fails to compile — BUILD_FAIL is the expected outcome.
program driver
  use gap_slice_lhs_mod, only: stress, dbl
  implicit none
  integer :: i
  logical :: ok
  call gap_slice_lhs_assign()
  ok = .true.
  do i = 1, 9
    if (abs(stress(i) - 2.0d0 * i) > 1.0d-12) ok = .false.
  end do
  if (ok) then
    print *, 'PASS: module 1D slice LHS col RHS OK'
    do i = 1, 9
      print '(i2, f8.2)', i, stress(i)
    end do
  else
    print *, 'FAIL: stress mismatch'
  end if
end program driver
