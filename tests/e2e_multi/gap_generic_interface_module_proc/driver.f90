! gap_generic_interface_module_proc — native Fortran entry point.  Calls the
! converted consumer, which must reach the native module procedure `gi`.
program driver
  implicit none
  integer :: k
  call s(5, k)
  if (k == 7) then
    write(6,*) 'PASS'
  else
    write(6,*) 'FAIL ', k
  end if
end program driver
