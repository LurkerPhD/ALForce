! gap_use_kind_real_downgrade.f90
!
! Source: benchmarks/MYSTRAN/Source/UTIL/OUTER_PRODUCT.f90
! Production cycle: UTIL/OUTER_PRODUCT  FAIL: DIFF
!   (shell_strain_curvature_quad8.bdf, 21 diffs)
!
! Root cause: an INTEGER kind parameter imported via
!   "USE <module>, ONLY: <K>" is not resolved inside a "REAL(<K>)"
!   type declaration.  alforce silently downgrades REAL(K) to the
!   default f2c_real (float, 4 bytes) instead of f2c_r8 (double,
!   8 bytes), so 8-byte precision is lost and numerical results differ.
!
! Fortran:   PASS (X keeps double precision -> prints PASS)
! alforce:   FAIL (DIFF - X truncated to float -> prints FAIL)
      MODULE GAP_KIND
        IMPLICIT NONE
        INTEGER, PARAMETER :: DOUBLE = 8
      END MODULE GAP_KIND

      PROGRAM GAP_USE_KIND_REAL_DOWNGRADE
        USE GAP_KIND, ONLY: DOUBLE
        IMPLICIT NONE
        REAL(DOUBLE) :: X
        X = 1.0D0 + 1.0D-10
        IF (X > 1.0D0) THEN
          PRINT *, 'PASS'
        ELSE
          PRINT *, 'FAIL'
        END IF
        PRINT *, X
      END PROGRAM GAP_USE_KIND_REAL_DOWNGRADE
