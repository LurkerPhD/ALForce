C gap_wh_forfil.f — Source: benchmarks/NASTRAN-95/source/mis/forfil.f
C Siege cycle: forfil  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Feature: DO loop variable I is referenced after the loop via a GOTO
C exit target. In a FUNCTION context, the codegen declares I in the
C for-init-statement (for-loop scope), making it inaccessible at
C the goto target label after the loop body.
C Extracted from forfil.f lines 17, 29.
      INTEGER FUNCTION FORFIL(N)
      DIMENSION FIST(10)
      DATA FIST /1, 2, 3, 4, 5, 6, 7, 8, 9, 10/
      NN = 5
      DO 2001 I = 1, NN, 2
      IF (FIST(I) .EQ. N) GO TO 2010
 2001 CONTINUE
      FORFIL = 0
      RETURN
 2010 J = FIST(I+1)
      FORFIL = J
      RETURN
      END
