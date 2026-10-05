! gap_char_len_inquiry_expr_abi — WRITE_TSET.f90 equivalent: the ONLY unit
! converted to C++ (mirrors WRITE_TSET.f90 converted while DOF_TABLES.f90 /
! SCONTR.f03 / PENTIUM_II_KIND.f90 stay native).  Prints TSET elements with
! an A2 FORMAT exactly like WRITE_TSET's FORMAT 58 = 6(7X,A2).
!
! Fortran:   PASS (A2 prints 2-char fields 'SG SB L')
! alforce:   FAIL (DIFF — see below)
subroutine consumer
  use dof_m, only: tset
  implicit none
  integer :: i
  write(6,'(3(1X,A2))') (tset(1,i), i=1,3)
end subroutine consumer
