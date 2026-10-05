C gap_wh_frrd1d.f — Source: benchmarks/NASTRAN-95/source/mis/frrd1d.f
C In ENTRY shared body, for loop var (I) gets f2c_integer inline decl.
C goto(50) inside the loop jumps to label(50) BEFORE the for loop,
C crossing the inline declaration → "goto skips initialization" error.
C This only happens for has-params ENTRY where backward-GOTO scan
C retrocedes _shared_start to include the for loop in shared body.
C Fortran:   OK (compile & run)
C alforce:   FAIL (BUILD_FAIL — goto skips initialization)
      PROGRAM GAP_WH_FRRD1D
      CALL WORK(5)
      END
      SUBROUTINE WORK(N)
      INTEGER N
      DIMENSION D(5)
      INTEGER I
      GO TO 10
      ENTRY ENTRYFN(N)
      N = N + 1
   10 DO 100 I = 1, N
      D(I) = 42
      IF (I .EQ. 3) GO TO 50
      GO TO 60
   50 D(I) = 99
   60 CONTINUE
  100 CONTINUE
      PRINT *, 'PASS'
      RETURN
      END
