! gap_module_1d_slice_lhs_col_rhs_variant — native Fortran entry point.
! Calls both converted subroutines and prints a self-checking PASS line.
program driver
  use gap_slice_lhs_var_mod, only: stress, dbl
  implicit none
  integer :: i
  logical :: ok
  call gap_slice_lhs_assign_row()
  ok = .true.
  do i = 1, 9
    if (abs(stress(i) - 3.0d0 * i) > 1.0d-12) ok = .false.
  end do
  call gap_slice_lhs_assign_scalar()
  do i = 1, 9
    if (abs(stress(i) - 7.0d0) > 1.0d-12) ok = .false.
  end do
  if (ok) then
    print *, 'PASS: module 1D slice LHS row-section + scalar broadcast OK'
    do i = 1, 9
      print '(i2, f8.2)', i, stress(i)
    end do
  else
    print *, 'FAIL: stress mismatch'
  end if
end program driver
