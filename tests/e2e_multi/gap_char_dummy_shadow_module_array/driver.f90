! gap_char_dummy_shadow_module_array — native Fortran entry point.
program driver
  use gap_shadow_mod
  implicit none
  allocate(title(1))
  title(1) = 'HELLO WORLD'
  call host()
end program driver
