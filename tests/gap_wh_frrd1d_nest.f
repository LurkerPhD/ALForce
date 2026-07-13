C gap_wh_frrd1d_nest.f — Source: benchmarks/NASTRAN-95/source/mis/frrd1d.f
C ENTRY body with alt-return causes _shared_start retrocession, creating
C duplicate shared body. Labels 420/421 in nested DoLoop are skipped
C in second copy due to _used_labels dedup — "goto skips initialization".
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL — goto skips init of loop var)
      PROGRAM GAP_WH_FRRD1D_NEST
      CALL WORK(4)
      END
      SUBROUTINE WORK(N)
      INTEGER N
      DIMENSION D(4)
      GO TO 10
C Label 900 before ENTRY — target for alt-return retrocession
  900 CONTINUE
      RETURN
      ENTRY ENTRYFN(N)
C Alt-return to 900: causes _shared_start to retrocede past
C the entry body, pulling the DoLoop into the second copy
      CALL AUX(*900)
      N = N + 1
C Shared body: DO loop with inner labels
   10 DO 100 I = 1, N
        D(I) = 42
        IF (I .EQ. 3) GO TO 50
        GO TO 60
   50   D(I) = 99
   60   CONTINUE
  100 CONTINUE
      PRINT *, 'PASS'
      RETURN
C Shared body (after label 900): more code with labels
      ENTRY ENTRYFN2(N)
      N = N + 2
      DO 200 I = 1, N
        IF (I .EQ. 2) GO TO 150
        GO TO 160
  150   D(I) = 55
  160   CONTINUE
  200 CONTINUE
      PRINT *, 'PASS2'
      END
      SUBROUTINE AUX(*)
      RETURN 1
      END
