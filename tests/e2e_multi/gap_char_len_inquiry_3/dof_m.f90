! gap_char_len_inquiry_3 — MODULE DOF_M equivalent (DOF_TABLES.f90:
! CHARACTER(LEN(TSET_CHR_LEN)) :: TSET) plus a WRITE_TSET-like driver that
! prints TSET with an A2 FORMAT.
!
! Fortran:   PASS (A2 prints 2-char fields 'SG SB L' then 'PASS')
! alforce:   FAIL (DIFF — TSET is f2c::fstring<1>, so A2 prints 1-char fields
!             'S S L' and the run output differs from Fortran)
!
! See kind_m.f90 header for the root-cause chain.
module dof_m
  use scontr_m, only: tset_chr_len
  implicit none
  character(len(tset_chr_len)) :: tset(2,6)
end module dof_m

program driver
  use dof_m
  implicit none
  tset(1,1) = 'SG'
  tset(1,2) = 'SB'
  tset(2,1) = 'L'
  write(6,'(3(1X,A2))') tset(1,1), tset(1,2), tset(2,1)
  write(6,*) 'PASS'
end program driver
