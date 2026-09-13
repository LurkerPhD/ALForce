! gap_module_proc_rename_owner — native Fortran entry point.  x=0 must give
! 100 from module A's `shared` and 200 from module B's — swapped or duplicated
! owners are caught by either value.
program driver
  implicit none
  integer :: k, k2
  call consume(0, k, k2)
  if (k == 100 .and. k2 == 200) then
    write(6,*) 'PASS'
  else
    write(6,*) 'FAIL ', k, k2
  end if
end program driver
