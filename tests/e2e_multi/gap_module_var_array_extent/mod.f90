! gap_module_var_array_extent — external (unconverted) module defining an
! integer variable used as an explicit-shape array extent by the converted
! subroutine.  The module stays native Fortran in the mixed build, mirroring
! MODEL_STUF / SCONTR in the MYSTRAN pipeline.
module gap_extent_mod
  implicit none
  integer :: n = 3
end module gap_extent_mod
