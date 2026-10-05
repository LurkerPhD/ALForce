C gap_wh_forfil.f — Source: benchmarks/NASTRAN-95/source/mis/forfil.f
C Siege cycle: forfil  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C alforce:   FAIL (BUILD_FAIL)
C
C Feature: DO loop variable I is referenced after the loop via a GOTO
C exit target. When a FUNCTION/SUBROUTINE has a DO loop with a GOTO
C that jumps to a label after the loop, and the DO variable is used
C at that label, the codegen must hoist the DO variable to function
C scope instead of declaring it in the for-init-statement.
      PROGRAM GAP_WH_FORFIL
      DIMENSION FIST(10)
      DATA FIST /1, 2, 3, 4, 5, 6, 7, 8, 9, 10/
      NN = 5
      DO 2001 I = 1, NN, 2
      IF (FIST(I) .EQ. 3) GO TO 2010
 2001 CONTINUE
      PRINT *, 'NOT FOUND'
      STOP
 2010 J = FIST(I+1)
      PRINT *, 'FOUND', J
      END
