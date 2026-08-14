! gap_module_var_array_extent — native Fortran entry point.
program driver
  implicit none
  real(8) :: m(3, 3)
  call fill_mat(m)
  write(6, '(f6.1)') m(1, 1)
  write(6, '(f6.1)') m(3, 3)
end program driver
