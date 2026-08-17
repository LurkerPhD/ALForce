! gap_module_alloc_array_slice_bare — native Fortran entry point.  Allocates
! the module arrays, initializes rsnorm, calls the converted subroutine, and
! prints the results so the Fortran reference output is self-checking.
program driver
  use gap_alloc_slice_mod, only: rsnorm, grid_snorm
  implicit none
  allocate(rsnorm(2, 3), grid_snorm(3, 3))
  rsnorm(1, :) = (/ 1.0, 2.0, 3.0 /)
  rsnorm(2, :) = (/ 4.0, 5.0, 6.0 /)
  call gap_alloc_slice()
  write(6, '(3f6.1)') grid_snorm(1, :)
  write(6, '(3f6.1)') grid_snorm(2, :)
  write(6, '(3f6.1)') grid_snorm(3, :)
end program driver
