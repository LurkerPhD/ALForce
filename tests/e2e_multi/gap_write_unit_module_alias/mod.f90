! gap_write_unit_module_alias — external module defining an I/O unit variable
! that the using unit imports under a DIFFERENT local spelling.
!
! This module is NOT converted (stays native Fortran), so the C++ side must
! reference the Fortran-mangled symbol of the module's ORIGINAL name
! (F2C_ABI_MODULE(gap_write_unit_alias_mod, iount_out)) — never the local
! alias spelling, which has no link symbol anywhere.
module gap_write_unit_alias_mod
  implicit none
  integer :: iount_out = 6   ! unit 6 = stdout
end module gap_write_unit_alias_mod
