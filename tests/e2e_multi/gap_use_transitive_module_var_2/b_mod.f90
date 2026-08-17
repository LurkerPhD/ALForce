! gap_use_transitive_module_var_2 — leaf module that DEFINES the variable `x`.
! This module is NOT converted (stays native Fortran).  Its `x` reaches the
! using unit transitively: a_mod does `use b_mod, only: x`, and the using unit
! does a bare `use a_mod` (no `only:` list) which imports everything a_mod can
! see — including the use-associated `x`.
module b_mod
  implicit none
  integer :: x = 7
end module b_mod
