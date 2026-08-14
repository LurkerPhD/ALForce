! gap_module_var_subscript_ref — external (unconverted) module defining a
! CHARACTER scalar and a REAL array, both used through subscripts/slices/
! substrings by the converted subroutine.  The module stays native Fortran in
! the mixed build, mirroring SCONTR (SOL_NAME) and MODEL_STUF (ME) in the
! MYSTRAN pipeline.
module gap_subscript_mod
  implicit none
  character(5) :: sol_name = 'MODES'
  real(8) :: me(3,3)
end module gap_subscript_mod
