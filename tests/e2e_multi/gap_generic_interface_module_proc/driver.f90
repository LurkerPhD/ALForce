! gap_generic_interface_module_proc — native Fortran entry point.  Calls the
! converted consumer, which must reach `gi` through the generic interface.
program driver
  implicit none
  integer :: k
  call consume(5, k)
  if (k == 7) then
    write(6,*) 'PASS'
  else
    write(6,*) 'FAIL ', k
  end if
end program driver
