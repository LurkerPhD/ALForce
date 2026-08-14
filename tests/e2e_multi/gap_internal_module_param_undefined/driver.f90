! gap_internal_module_param_undefined — native Fortran entry point.
program driver
  real(8) :: x
  call get_zero(x)
  write(6, '(f5.1)') x
end program driver
