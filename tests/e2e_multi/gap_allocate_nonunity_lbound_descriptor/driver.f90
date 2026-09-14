! gap_allocate_nonunity_lbound_descriptor — native Fortran entry point.
! NROW1 is 3, not 1: a default-1 lower bound misaddresses every element.
program driver
  implicit none
  integer :: ok
  call consume(3, 7, ok)
  if (ok == 1) then
    write(6,*) 'PASS'
  else
    write(6,*) 'FAIL ', ok
  end if
end program driver
