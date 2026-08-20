! gap_char_len_inquiry_3 — MODULE SCONTR_M equivalent (SCONTR.f03):
! CHARACTER(2*BYTE) :: TSET_CHR_LEN with BYTE USE-imported from KIND_M.
!
! See kind_m.f90 header for the root-cause chain.
module scontr_m
  use kind_m, only: byte
  implicit none
  character(2*byte) :: tset_chr_len = '  '
end module scontr_m
