! gap_char_arr_elem_substr_clear — module defining the element-type table
! ETYPE(:), mirroring MODEL_STUF's `CHARACTER(8*BYTE), ALLOCATABLE :: ETYPE(:)`
! in the MYSTRAN production build.  The module stays native Fortran in the
! mixed build, exactly as MODEL_STUF.f03 does in the mixed MYSTRAN binary.
module gap_char_arr_elem_substr_clear_mod
  implicit none
  character(8), allocatable :: etype(:)
end module gap_char_arr_elem_substr_clear_mod
