! gap_module_param_array_extent — external (unconverted) module defining an
! integer PARAMETER constant.  The module stays native Fortran in the mixed
! build, mirroring SCONTR (METYPE) in the MYSTRAN pipeline.
module gap_par_extent_mod
  implicit none
  integer, parameter :: n = 3
end module gap_par_extent_mod
