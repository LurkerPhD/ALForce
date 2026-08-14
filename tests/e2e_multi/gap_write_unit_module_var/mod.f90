! gap_write_unit_module_var — external module defining the I/O unit variable.
! This module is NOT converted (stays native Fortran), mirroring how the
! production module IOUNT1 is external (TODO/fallback) while
! ARPACK_INFO_MSG.f90 is converted to C++.
module gap_write_unit_mod
  implicit none
  integer :: err = 6   ! unit 6 = stdout
end module gap_write_unit_mod
