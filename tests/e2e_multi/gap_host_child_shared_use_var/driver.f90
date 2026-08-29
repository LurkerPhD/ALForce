! gap_host_child_shared_use_var — native Fortran entry point.  Calls the
! converted subroutine so its stdout output is emitted, giving the Fortran
! reference output for the character-for-character diff.
program driver
  implicit none
  call gap_hcs()
  write(6, '(a)') 'done'
end program driver
