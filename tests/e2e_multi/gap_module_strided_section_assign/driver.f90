! gap_module_strided_section_assign — native Fortran entry point.  Fills TBL
! with 1..9, calls the converted subroutine (which must zero ONLY the odd
! indices via a descending stride), then prints a self-checking PASS line.
! A dropped step zeroes all 9 elements → the even indices mismatch → FAIL.
program driver
  use gap_step_mod, only: tbl
  implicit none
  integer :: i
  logical :: ok
  do i = 1, 9
    tbl(i) = real(i, 8)
  end do
  call zero_odds()
  ok = .true.
  do i = 1, 9, 2
    if (abs(tbl(i)) > 1.0d-12) ok = .false.        ! odd  → must be 0
  end do
  do i = 2, 8, 2
    if (abs(tbl(i) - real(i, 8)) > 1.0d-12) ok = .false.   ! even → must be intact
  end do
  if (ok) then
    print *, 'PASS: strided section assign OK'
  else
    print *, 'FAIL: strided section assign mismatch'
  end if
  print '(9f6.1)', tbl
end program driver
