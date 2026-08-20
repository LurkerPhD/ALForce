! gap_char_len_inquiry_expr_abi — SCONTR.f03 equivalent: a CHARACTER whose
! length is the expression 2*BYTE with BYTE USE-imported from KIND_M.  Stays
! native Fortran in the mixed build (mirrors SCONTR.f03, never converted).
module scontr_m
  use kind_m, only: byte
  implicit none
  character(2*byte) :: tset_chr_len = '  '
end module scontr_m
