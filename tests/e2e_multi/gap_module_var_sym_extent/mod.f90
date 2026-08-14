! gap_module_var_sym_extent — external (unconverted) module defining a REAL
! array whose explicit-shape extent is a parameter symbol (n), not an integer
! literal.  The module stays native Fortran in the mixed build, mirroring
! PARAMS (EPSIL(MEPSIL)), DEBUG_PARAMETERS (DEBUG(NDEBUG)) and MODEL_STUF
! (EMG_IFE(MEFE,MEFEI), NELGP(METYPE), EPROP(MEPROP)) in the MYSTRAN pipeline.
module gap_sym_extent_mod
  implicit none
  integer, parameter :: n = 3
  real(8) :: arr(n)
end module gap_sym_extent_mod
