! gap_use_only_external_var — external module defining a mutable variable.
! This module is NOT converted (stays native Fortran), mirroring how the
! production modules (SCONTR / IOUNT1 / PARAMS / MODEL_STUF) are external
! (TODO/fallback) while ARPACK_INFO_MSG.f90 is converted to C++.
module gap_use_only_mod
  implicit none
  integer :: fatal_err = 0
end module gap_use_only_mod
