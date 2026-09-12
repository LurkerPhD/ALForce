! gap_native_module_scope_kind — the native module under test.
!
! Both declarations carry a KIND SELECTOR SYMBOL imported from MOD_KINDS:
!   xd : REAL(dp) — the selector matters whenever the default real is not 8
!                  (i.e. under -i4)
!   xs : REAL(sp) — the selector matters whenever the default real is not 4
!                  (i.e. under -i8)
! Path B's hand-written AST derivation resolves kind selectors for
! DERIVED-TYPE MEMBERS ONLY, so a MODULE-SCOPE declaration silently gets the
! default REAL width.  Whichever of the two the default happens to match looks
! fine, which is why BOTH are needed to make the divergence visible in every
! configuration.
!
! 1/3 is used so a 4-byte view of an 8-byte value (or vice versa) is
! distinguishable at printed precision.
module mod_b
  use mod_kinds, only: dp, sp
  implicit none
  real(dp) :: xd = 1.0_8 / 3.0_8
  real(sp) :: xs = 1.0_4 / 3.0_4
end module mod_b
