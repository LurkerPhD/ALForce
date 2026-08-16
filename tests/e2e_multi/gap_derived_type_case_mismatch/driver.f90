! gap_derived_type_case_mismatch — native Fortran entry point.
! Calls the converted subroutine then prints the module variable so the
! Fortran reference output is self-checking: WRITE_F06 becomes .FALSE.
! (set by cc_strn), WRITE_OP2/WRITE_PCH stay .TRUE. → prints F T T.
program driver
  use desc_mod
  implicit none
  STRN_OUT%WRITE_F06 = .TRUE.
  STRN_OUT%WRITE_OP2 = .TRUE.
  STRN_OUT%WRITE_PCH = .TRUE.
  call cc_strn
  write(6, '(l1)') STRN_OUT%WRITE_F06
  write(6, '(l1)') STRN_OUT%WRITE_OP2
  write(6, '(l1)') STRN_OUT%WRITE_PCH
end program driver
