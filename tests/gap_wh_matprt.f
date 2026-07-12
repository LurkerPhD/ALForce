C gap_wh_matprt.f — Source: benchmarks/NASTRAN-95/source/mis/matprt.f
C Siege cycle: matprt  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Two bugs:
C 1. ENTRY body references label_110 via goto in the shared trailing
C    body, but label_110 is defined before the ENTRY point.
C 2. Alt-return label stubs emit MESAGE with name.data() but 'name'
C    is not declared in the subroutine.
      SUBROUTINE SUB (*)
      INTEGER X
110   X = 2
120   RETURN 1
      ENTRY ENT
      IF (X .EQ. 1) GOTO 120
      GOTO 110
      X = 3
      END

      PROGRAM MAIN
      CALL SUB (*10)
      PRINT *, 'PASS'
      RETURN
10    PRINT *, 'FAIL'
      END
