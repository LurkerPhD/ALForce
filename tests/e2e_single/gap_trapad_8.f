C gap_wh_trapad_8.f - Source: benchmarks/NASTRAN-95/source/mis/trapad.f
C Prod cycle: trapad  Failure: BUILD_FAIL
C A 2D array in a SUBROUTINE with SAVE, EQUIVALENCEd with larger 1D arrays
C shared across multiple EQUIVALENCE groups at different offsets.
C alforce skips 2D view creation for static SUBROUTINE-local variables
C (generator.py L14443: "not (is_static and self.current_function)"),
C generating flat 1D array + 2D indexing -> "2-arg call requires 2D array"
      SUBROUTINE TRAPAD_GAP
      DOUBLE PRECISION BMASS(3,3), BMBSS(9), ACURL(25), ACURP1(8),
     1                 ACURP2(4)
      SAVE BMASS, ACURL, ACURP1, ACURP2
      EQUIVALENCE (BMASS(1,1), ACURL(1))
      EQUIVALENCE (ACURP1(1), ACURL(10))
      EQUIVALENCE (ACURP2(1), ACURL(18))
      INTEGER I, J
C
      DO I = 1, 3
          DO J = 1, 3
              BMASS(I, J) = I * J
          END DO
      END DO
C
      PRINT *, BMASS(1, 1), BMASS(3, 3)
      END

      PROGRAM MAIN
      CALL TRAPAD_GAP
      PRINT *, 'PASS: trapad gap test'
      END
