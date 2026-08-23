! gap_size_module_alloc_array — native Fortran entry point.
! ALLOCATE stays in native Fortran so the converted unit contains only the
! SIZE() inquiry under test (no ALLOCATE → resize lowering).
program driver
  use gap_size_mod
  implicit none
  allocate(arr(10))
  call check_size(10)
end program driver
