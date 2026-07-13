C gap_wh_frrd1d_2.f — Source: benchmarks/NASTRAN-95/source/mis/frrd1d.f
C In ENTRY shared body, nested DO loops cause GOTO to skip init of
C inner loop variable. The shared body copy lacks labels from the
C inner loop, so gotos reference labels in the first copy's scope
C which are after loop variable declarations.
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL — goto skips initialization)
      PROGRAM GAP_WH_FRRD1D_2
      CALL WORK(3, 2)
      END
      SUBROUTINE WORK(A, B)
      INTEGER A, B
      DIMENSION D(3, 2)
      INTEGER I, J
      GO TO 10
      ENTRY ENTRYFN(A, B)
      A = A + 1
   10 DO 100 I = 1, A
        DO 200 J = 1, B
          IF (I .EQ. 2 .AND. J .EQ. 2) GO TO 50
          D(I, J) = 42
          GO TO 60
   50     D(I, J) = 99
   60     CONTINUE
  200   CONTINUE
  100 CONTINUE
      PRINT *, 'PASS'
      RETURN
      END
