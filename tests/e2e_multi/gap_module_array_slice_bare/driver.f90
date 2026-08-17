! gap_module_array_slice_bare — native Fortran entry point.  Initializes the
! module arrays, calls the converted subroutine, and prints the results so
! the Fortran reference output is self-checking.
program driver
  use gap_slice_mod, only: rsnorm, grid_snorm
  implicit none
  rsnorm(1, :) = (/ 1.0, 2.0, 3.0 /)
  rsnorm(2, :) = (/ 4.0, 5.0, 6.0 /)
  call gap_slice()
  write(6, '(3f6.1)') grid_snorm(1, :)
  write(6, '(3f6.1)') grid_snorm(2, :)
  write(6, '(3f6.1)') grid_snorm(3, :)
end program driver
