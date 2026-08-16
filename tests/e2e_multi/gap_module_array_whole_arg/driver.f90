! gap_module_array_whole_arg — native Fortran entry point.
! ALLOCATE stays in native Fortran so the converted unit contains only the
! whole-array argument passing under test (no ALLOCATE → resize lowering).
program driver
  use gap_arr_mod
  implicit none
  allocate(iv(3))
  iv(1) = 42
  iv(2) = 7
  iv(3) = 1
  call fill_arrays(3)
end program driver
