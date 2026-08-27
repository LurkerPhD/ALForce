! gap_size_module_fixed_array_variant — native Fortran entry point.
! Initializes the module array and calls the converted subroutine.
program driver
  use gap_size_variant_mod, only: arr
  implicit none
  arr = 0.0d0
  arr(1, 2) = 3.5d0
  call check_variant()
end program driver
