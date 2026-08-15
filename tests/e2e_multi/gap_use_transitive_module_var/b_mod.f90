! gap_use_transitive_module_var — leaf module that DEFINES the variable `x`.
! This module is NOT converted (stays native Fortran).  Its `x` reaches the
! using unit transitively: a_mod does `use b_mod, only: x`, and the using unit
! does `use a_mod, only: x`.
module b_mod
  implicit none
  integer :: x = 7
end module b_mod
