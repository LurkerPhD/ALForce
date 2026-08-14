! gap_use_only_external_alloc_array — native Fortran entry point.
program driver
  use gap_ext_alloc_mod, only: edat
  implicit none
  integer :: v
  allocate(edat(3))
  edat = (/10, 20, 30/)
  call get_elem(2, v)
  write(6, '(i4)') v
  deallocate(edat)
end program driver
