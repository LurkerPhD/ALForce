! gap_module_allocate_resize_bare — native-Fortran module (mirrors SCONTR)
! defining an INTEGER PARAMETER METYPE and a plain INTEGER NELE, both
! USE-imported by the converted subroutine.
module gap_cnt_mod
  implicit none
  integer, parameter :: metype = 4
  integer :: nele = 3
end module gap_cnt_mod
