! gap_module_allocate_resize_bare — native-Fortran module (mirrors MODEL_STUF)
! declaring explicit-shape arrays with DATA-style initialization and an
! ALLOCATABLE array etype.  Only used to exercise USE-imported variable
! references inside the converted subroutine's loops.
module gap_stuf_mod
  use gap_cnt_mod, only: metype
  implicit none
  character(8) :: elmtyp(metype) = (/'BAR     ', 'ROD     ', 'QUAD4   ', 'TRIA3   '/)
  integer      :: nelgp(metype)   = (/ 2, 1, 4, 3 /)
  character(8), allocatable :: etype(:)
  character(8) :: type = ' '
end module gap_stuf_mod
