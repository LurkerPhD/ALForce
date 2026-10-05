C gap_wh_amgb1b.f — Regression test for complex**integer exponentiation:
C   Fortran uses binary exponentiation for COMPLEX**INTEGER; alforce must
C   match this numerically.
C
C Extracted from: benchmarks/NASTRAN-95/source/mis/amgb1b.f
C Original: convergence loops compute CN(L)**JK where JK is INTEGER.
C
C ifort:     OK (compile & run)
C alforce:   PASS (after fix — binary exponentiation in pow)
C
      PROGRAM GAP_WH_AMGB1B
      COMPLEX CN, ST, ST2
      INTEGER JK
      JK = 3
      CN = (0.5, 0.3)

C     CN**3 with literal exponent — uses binary exponentiation
      ST = CN**3

C     CN**JK with variable exponent — uses pow(), must match CN**3
      ST2 = CN**JK

      PRINT *, 'CN**3  = ', ST
      PRINT *, 'CN**JK = ', ST2

C     Both should be approximately equal (threshold comparison)
      IF (ABS(ST - ST2) .LT. 1.0E-12) THEN
         PRINT *, 'PASS'
      ELSE
         PRINT *, 'FAIL: mismatch'
      END IF
      END
