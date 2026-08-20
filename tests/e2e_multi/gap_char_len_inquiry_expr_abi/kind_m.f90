! gap_char_len_inquiry_expr_abi — CHARACTER array whose element length comes
! from LEN() of a module variable whose OWN length is a cross-module
! expression, accessed from a converted unit.
!
! Mirrors MYSTRAN: PENTIUM_II_KIND.f90 (BYTE=1) → SCONTR.f03
! (CHARACTER(2*BYTE) :: TSET_CHR_LEN) → DOF_TABLES.f90
! (CHARACTER(LEN(TSET_CHR_LEN)), ALLOCATABLE :: TSET(:,:)) → WRITE_TSET.f90
! (converted, prints TSET with A2 format).
module kind_m
  implicit none
  integer, parameter :: byte = 1
end module kind_m
