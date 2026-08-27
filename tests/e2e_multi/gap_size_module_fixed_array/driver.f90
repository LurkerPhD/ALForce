! gap_size_module_fixed_array — native Fortran entry point.  The converted
! unit is sub.f90 (SIZE() inquiry on the module fixed-size array).
program driver
  use gap_size_fixed_mod, only: arr
  implicit none
  arr = 1.0d0
  call check_size(12)
end program driver
