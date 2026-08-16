! gap_automatic_array_module_bound — external (unconverted) module defining
! an integer variable used as the explicit-shape extent of a LOCAL automatic
! array in the converted subroutine.  The module stays native Fortran in the
! mixed build, mirroring SCONTR (NDOFL) in the MYSTRAN pipeline.
module gap_bound_mod
  implicit none
  integer :: n = 3
end module gap_bound_mod
