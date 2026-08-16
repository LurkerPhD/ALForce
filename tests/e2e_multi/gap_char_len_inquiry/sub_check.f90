! gap_char_len_inquiry — converted unit that imports STRE_OPT (declared with a
! LEN() inquiry over an external module's CHARACTER variable) from the external
! module MOD_B and compares it against a literal — exactly the
! `IF (STRE_OPT == 'VONMISES')` pattern in SHELL_STRESS_OUTPUTS.f90.
!
! Fortran:   PASS (STRE_OPT == 'VONMISES' → RES = 'Y')
! deepf2c:   FAIL (STRE_OPT lowered to f2c::fstring<1> → comparison false → 'N')
subroutine check_opt(res)
  use mod_b, only: stre_opt
  implicit none
  character(1), intent(out) :: res
  if (stre_opt == 'VONMISES') then
    res = 'Y'
  else
    res = 'N'
  end if
end subroutine check_opt
