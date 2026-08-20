! gap_char_len_inquiry_expr_abi — DOF_TABLES.f90 equivalent: a CHARACTER
! array whose element length is LEN(TSET_CHR_LEN) (a USE-imported variable
! whose own length is a cross-module expression).  Stays native Fortran in
! the mixed build (mirrors DOF_TABLES.f90, never converted).
module dof_m
  use scontr_m, only: tset_chr_len
  implicit none
  character(len(tset_chr_len)) :: tset(2,6)
end module dof_m
