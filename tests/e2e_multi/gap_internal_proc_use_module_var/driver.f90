! gap_internal_proc_use_module_var — native Fortran entry point.
! Sets the module variable then calls the converted subroutine, printing the
! result so the Fortran reference output is self-checking.
program driver
  use mymod, only: ndofl
  implicit none
  ndofl = 5
  call foo()
  write(6, '(a,i3)') 'ndofl=', ndofl
end program driver
