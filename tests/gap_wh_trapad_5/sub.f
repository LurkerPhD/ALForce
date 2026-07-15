C gap_wh_trapad_5/sub.f — SUBROUTINE with static 2D EQUIVALENCE + overlapping groups
C Source: benchmarks/NASTRAN-95/source/mis/trapad.f
C Prod cycle: trapad  Failure: BUILD_FAIL
C Fortran:   OK
C deepf2c:   FAIL (static_assert: "2-arg call requires 2D array")
C
C Root cause: generator.py line 14443 skips creating a 2D array view for
C static variables inside functions (is_static && current_function).
C When a SUBROUTINE has a 2D array (BMASS(12,12)) EQUIVALENCE'd to a 1D
C array (ACURL(208)) that participates in additional EQUIVALENCE groups
C at different offsets (ACURP1 at ACURL(145), ACURP2 at ACURL(193)),
C the storage base variable is declared as static flat 1D array but the
C code still emits 2D subscript access (bmass(i,j)), causing a static_assert
C failure ("2-arg call requires 2D array").
      SUBROUTINE TRAPAD_SUB(ARR)
      DOUBLE PRECISION BMASS(12,12),BMBSS(144),ACURL(208),ACURP1(48),
     1                 ACURP2(16)
      EQUIVALENCE (BMASS(1,1),ACURL(1),BMBSS(1))
      EQUIVALENCE (ACURP1(1),ACURL(145))
      EQUIVALENCE (ACURP2(1),ACURL(193))
      DOUBLE PRECISION ARR(144)
      INTEGER I, J
      SAVE BMASS, BMBSS, ACURL, ACURP1, ACURP2

      DO I = 1, 12
        DO J = 1, 12
          BMASS(I, J) = DBLE(I * 100 + J)
        END DO
      END DO

      DO I = 1, 144
        ARR(I) = BMBSS(I)
      END DO
      END
