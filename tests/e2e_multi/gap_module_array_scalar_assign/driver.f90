! gap_module_array_scalar_assign — native Fortran entry point.
! ALLOCATE stays in native Fortran so the converted unit contains only the
! whole-array scalar assignment under test (no ALLOCATE → resize lowering).
program driver
  use gap_array_mod
  allocate(dt(3,2), press(3,2))
  call fill_arrays()
end program driver
