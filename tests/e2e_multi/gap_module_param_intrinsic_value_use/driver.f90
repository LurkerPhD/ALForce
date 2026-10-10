! gap_module_param_intrinsic_value_use — driver (kept in Fortran; the gap is
! the conversion of user_sub.f90, so the driver only needs to exercise it).
program gap_driver
  use user_mod
  implicit none
  call p()
end program gap_driver
