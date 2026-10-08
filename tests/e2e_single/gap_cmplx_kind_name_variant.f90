! gap_cmplx_kind_name_variant — a named kind suffix must pin the LITERAL's own
! width, resolved from the module the unit actually USEd.
!
! Three proxy fixes for gap_cmplx_kind_name each leave a real defect standing,
! and this case fails under every one of them:
!
!  1. Special-casing CMPLX's KIND selector inside lowering (drop the third
!     operand, pick the constructor).  No CMPLX appears here at all.
!  2. Resolving the suffix NAME through the name-keyed global symbol table.
!     A_MOD and B_MOD both export `WP`, at different widths; the table holds
!     ONE symbol per spelling, so `USE B_MOD, ONLY : WP` read A_MOD's 4.
!     The import that names the module is the authority: check (K2).
!  3. Treating the suffix as decoration and keeping the file's default width.
!     Checks (K1) and (K2) both fail, because the two widths then agree.
!
! (K1) 0.1 is not exactly representable at either width, so `0.1_SP` and
! `0.1_DP` are DIFFERENT numbers and the comparison is FALSE in correct
! Fortran.  Widening the single-precision literal to the default makes them
! equal and the test wrongly succeeds.
!
! (K2) `WP` denotes B_MOD's 8, not A_MOD's 4, so `0.1_WP` must be the
! DOUBLE literal — byte-identical to `0.1_DP` and different from `0.1_SP`.
!
! Fortran:   PASS (prints OK twice)
! alforce (before the fix): FAIL (both literals took the file's default width;
!                                 K2 also read the wrong module's parameter)
      MODULE M_KIND_LIT
      IMPLICIT NONE
      INTEGER, PARAMETER :: SP = SELECTED_REAL_KIND(6)
      INTEGER, PARAMETER :: DP = SELECTED_REAL_KIND(15)
      END MODULE M_KIND_LIT

      MODULE A_MOD
      IMPLICIT NONE
      INTEGER, PARAMETER :: WP = 4
      END MODULE A_MOD

      MODULE B_MOD
      IMPLICIT NONE
      INTEGER, PARAMETER :: WP = 8
      END MODULE B_MOD

      PROGRAM GAP_CMPLX_KIND_NAME_VARIANT
      USE M_KIND_LIT, ONLY : SP, DP
      USE B_MOD, ONLY : WP
      IMPLICIT NONE
      REAL(WP) :: X
      X = 0.1_WP
      IF (0.1_SP == 0.1_DP) THEN
         PRINT *, 'FAIL: named-kind literal lost its width'
      ELSE
         PRINT *, 'OK: named-kind literals keep their widths'
      END IF
      IF (X == 0.1_DP) THEN
         PRINT *, 'OK: the imported kind parameter named its own module'
      ELSE
         PRINT *, 'FAIL: the imported kind parameter resolved elsewhere'
      END IF
      END PROGRAM GAP_CMPLX_KIND_NAME_VARIANT
