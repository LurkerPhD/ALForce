! gap_module_array_col_section — native Fortran entry point.  Calls the
! converted subroutine (which writes into the module array DIRECTOR via a
! column section) and prints a self-checking PASS line.  The C++ executable
! never links because sub.cpp fails to compile — BUILD_FAIL is the expected
! outcome.
program driver
  use gap_director_mod, only: director, melgp
  implicit none
  integer :: gp
  logical :: ok
  call set_directors()
  ok = .true.
  do gp = 1, melgp
    if (abs(director(1, gp) - 1.0d0 * gp) > 1.0d-12 .or. &
        abs(director(2, gp) - 2.0d0 * gp) > 1.0d-12 .or. &
        abs(director(3, gp) - 3.0d0 * gp) > 1.0d-12) ok = .false.
  end do
  if (ok) then
    print *, 'PASS: director columns OK'
    do gp = 1, melgp
      print '(3f8.2)', director(:, gp)
    end do
  else
    print *, 'FAIL: director mismatch'
  end if
end program driver
