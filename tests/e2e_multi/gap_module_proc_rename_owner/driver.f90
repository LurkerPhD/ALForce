! gap_module_proc_rename_owner — native Fortran entry point.  x=0 must give
! 100 from module A's `compute` and 200 from module B's — a swapped or
! duplicated owner fails on one of the two values.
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
