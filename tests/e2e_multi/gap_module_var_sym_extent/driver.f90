! gap_module_var_sym_extent — native Fortran entry point.
program driver
  use gap_sym_extent_mod, only: arr
  implicit none
  call fill_arr()
  write(6, '(f6.1)') arr(1)
  write(6, '(f6.1)') arr(3)
end program driver
