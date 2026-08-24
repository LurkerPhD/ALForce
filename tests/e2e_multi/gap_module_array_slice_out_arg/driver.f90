! gap_module_array_slice_out_arg — native Fortran entry point.  Zeroes the
! module array, calls the converted subroutine, and prints a self-checking
! PASS/FAIL line.  Fortran run: director(:,2) == (1,2,3) → PASS.  C++ run
! (current bug): the write into the slice argument is lost → director(:,2)
! stays all-zero → FAIL line → DIFF against the Fortran reference.
program driver
  use gap_mod_array_out, only: director
  implicit none
  integer :: gp, i
  director = 0.0d0
  gp = 2
  call gap_array_out_sub(gp)
  if (director(1,2) == 1.0d0 .and. director(2,2) == 2.0d0 .and. &
      director(3,2) == 3.0d0) then
    print *, 'PASS: director(:,2) written by callee'
  else
    print *, 'FAIL: director(:,2) NOT written by callee'
  end if
  do i = 1, 3
    print '(f8.4)', director(i, 2)
  end do
end program driver
