! gap_native_module_scope_kind — the CONVERTED unit.  Imports XD (REAL(dp)) and
! XS (REAL(sp)) from the native module MOD_B and compares each against the
! literal it was initialised with.
!
! A kind selector that Path B ignores shows up as the wrong storage width, so
! the C++ side reads the wrong bytes and the comparison fails.  Which variable
! exposes it depends on the configuration's default REAL width, so both are
! checked and both results are printed.
!
! Note: kind()/storage_size()/dble() on an external-module variable currently
! trip H008 (untyped HirFunctionCall) in ExprTypeResolutionPass, so this test
! compares values rather than inquiring widths.  That intrinsic gap is a
! separate finding; it is noted here, not conflated with the kind divergence.
subroutine check_kind(m_dp, m_sp)
  use mod_b, only: xd, xs
  implicit none
  integer, intent(out) :: m_dp, m_sp
  real(8)              :: want_dp
  real(4)              :: want_sp

  want_dp = 1.0_8 / 3.0_8
  want_sp = 1.0_4 / 3.0_4

  if (xd == want_dp) then
    m_dp = 1
  else
    m_dp = 0
  end if

  if (xs == want_sp) then
    m_sp = 1
  else
    m_sp = 0
  end if
end subroutine check_kind
