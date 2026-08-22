! Main: allocate via the (converted) subroutine, fill through an
! explicit-shape dummy, then read back via direct descriptor access
! (like SOLVE_GOA's WRITE I2_GOA(K)).
program main
  use mod_alloc_arr, only : iarr
  implicit none
  integer(4) :: i
  call my_alloc(4)
  call fill_via_shape(iarr)
  write(*, '(A,4I5)') 'readback:', (iarr(i), i = 1, 4)
  if (iarr(1) == 1 .and. iarr(2) == 2 .and. iarr(3) == 3 .and. iarr(4) == 4) then
    write(*, '(A)') 'SELFCHECK PASS'
  else
    write(*, '(A)') 'SELFCHECK FAIL'
  end if
end program main
