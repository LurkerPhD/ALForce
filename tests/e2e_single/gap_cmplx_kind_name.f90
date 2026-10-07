! gap_cmplx_kind_name — `CMPLX(x, y, KIND)` keeps the KIND argument even when
! it is a NAMED integer constant, but the runtime's complex constructors only
! accept a LITERAL kind selector.
!
! Source: benchmark/020-test-drive/test-drive/test/test_check.F90
!         `val = cmplx(3.3_sp, 1.0_sp, sp)` and the 18 sibling calls in
!         test_rsp_* / test_rdp_* / test_csp_* / test_cdp_* (19 of the 268
!         baseline errors, all in test_check.cpp)
! EDD cycle: 020-test-drive, baseline BUILD_FAIL
!         build_test_drive/f2c_log/baseline.log
!
! Root cause:
!   `sp` is a module PARAMETER equal to selected_real_kind(6), so the third
!   actual is a runtime integer value, not a compile-time overload selector.
!   The call is lowered with that argument still attached:
!       z = f2c::cmplx_float(3.3f, 1.0f, sp);
!       error: no matching function for call to
!              'cmplx_float(float, float, const f2c_i4&)'
!   while the same CMPLX without a KIND argument is emitted correctly as
!   `f2c::cmplx_float(3.3f, 1.0f)` and compiles.  The KIND argument selects the
!   RESULT type, so it must be consumed during lowering (by resolving the
!   value to a kind) instead of being passed through as a call argument.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (CPP_BUILD_FAIL — 'no matching function for call to
!                              cmplx_float(float, float, const f2c_i4&)')
      MODULE M_CMPLX
      IMPLICIT NONE
      INTEGER, PARAMETER :: SP = SELECTED_REAL_KIND(6)
      INTEGER, PARAMETER :: DP = SELECTED_REAL_KIND(15)
      CONTAINS
      SUBROUTINE BUILD( ZS, ZD )
         COMPLEX(SP), INTENT(OUT) :: ZS
         COMPLEX(DP), INTENT(OUT) :: ZD
         ZS = CMPLX(3.3_SP, 1.0_SP, SP)
         ZD = CMPLX(3.3_DP, 1.0_DP, DP)
      END SUBROUTINE BUILD
      END MODULE M_CMPLX

      PROGRAM GAP_CMPLX_KIND_NAME
      USE M_CMPLX, ONLY : SP, DP, BUILD
      IMPLICIT NONE
      COMPLEX(SP) :: ZS
      COMPLEX(DP) :: ZD
      CALL BUILD(ZS, ZD)
      IF (REAL(ZS, SP) == 3.3_SP .AND. AIMAG(ZS) == 1.0_SP .AND. &
          REAL(ZD, DP) == 3.3_DP .AND. AIMAG(ZD) == 1.0_DP) THEN
         PRINT *, 'OK: named-kind CMPLX built both precisions'
      ELSE
         PRINT *, 'FAIL: ', ZS, ZD
      END IF
      END PROGRAM GAP_CMPLX_KIND_NAME
