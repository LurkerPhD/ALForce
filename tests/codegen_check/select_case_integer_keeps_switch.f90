! CODEGEN_CHECK
! CHECK: HAS switch
!
!     An INTEGER `SELECT CASE` has a C++ `switch` equivalent and must KEEP
!     it.  This is the other side of the CHARACTER-selector fix
!     (tests/e2e_single/select_case_character_selector.f): a CHARACTER
!     selector must lower to an if-chain (C++ switch needs an integral
!     controlling expression — `switch quantity not an integer`), but the
!     repair must not be "lower every SELECT CASE to an if-chain", which
!     would silently drop the switch the integer case is entitled to.
!
!     Textual, not behavioural: both forms produce the same output, so a
!     run-and-diff cannot tell them apart.  Pinning it needs the generated
!     text, which is what a codegen_check is for.
!
!     The selector is a plain integer variable so the emitted form is
!     unambiguous — no range cases (those legitimately take the if-chain
!     path and have no switch equivalent).
      PROGRAM SELINTSW
      IMPLICIT NONE
      INTEGER :: K
      K = 2
      SELECT CASE (K)
      CASE (1)
        PRINT *, 'one'
      CASE (2)
        PRINT *, 'two'
      END SELECT
      END
