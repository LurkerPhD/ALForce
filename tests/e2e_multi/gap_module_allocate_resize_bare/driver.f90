! gap_module_allocate_resize_bare — native Fortran entry point.  Allocates
! etype, calls the converted subroutine and self-checks its output.
program driver
  use gap_stuf_mod, only: etype, type
  use gap_out4_mod, only: otm_elfe
  implicit none
  integer :: i
  allocate(etype(3))
  do i = 1, 3
    etype(i) = 'BAR     '
  enddo
  type = ' '
  call gap_sub('OTM_ELFE')
  if (type == 'BAR     ' .and. allocated(otm_elfe)) then
    write(*,'(a)') 'SELF-CHECK PASS'
  else
    write(*,'(a)') 'SELF-CHECK FAIL'
  endif
end program driver
