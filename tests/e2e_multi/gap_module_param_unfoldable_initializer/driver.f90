! gap_module_param_unfoldable_initializer — driver (kept in Fortran; the gap is
! the conversion of mod.f90 + sub.f90, so the driver only exercises the consumer).
program gap_driver
  implicit none
  call consume_unfoldable_params()
end program gap_driver
