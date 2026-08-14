! gap_use_only_external_var_crossdir — external module defining a mutable
! variable.  This module lives in a SUBDIRECTORY (mods/) and is NOT converted
! (stays native Fortran), mirroring how the production modules
! (SCONTR / IOUNT1 / PARAMS / MODEL_STUF in Source/Modules/) are in a different
! directory than the converted unit (Source/ARPACK/ARPACK_INFO_MSG.f90).
module cross_mod
  implicit none
  integer :: fatal_err = 0
end module cross_mod
