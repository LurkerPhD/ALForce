! gap_use_only_external_var_sibling — external module defining a mutable
! variable.  This module lives in a SIBLING directory (mod/) of the converted
! unit's directory (sub/), and is NOT converted (stays native Fortran),
! mirroring how the production modules (SCONTR / IOUNT1 / PARAMS / MODEL_STUF
! in Source/Modules/) are in a sibling directory of the converted unit
! (Source/ARPACK/ARPACK_INFO_MSG.f90).
module sibling_mod
  implicit none
  integer :: fatal_err = 0
end module sibling_mod
