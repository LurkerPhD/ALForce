! gap_use_transitive_module_var_2 — intermediate module: USEs b_mod and thus
! re-exports `x` to any unit that does `use a_mod`.  Fortran use-association is
! transitive by default (a use-associated entity keeps its public/private
! attribute from its defining module, and `x` is public here), so
! `use a_mod` (WITHOUT `only:`) makes `x` visible even though `x` is declared
! in b_mod, not in a_mod itself.
!
! This module is NOT converted (stays native Fortran).
module a_mod
  use b_mod, only: x
  implicit none
end module a_mod
