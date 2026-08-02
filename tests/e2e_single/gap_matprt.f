C gap_wh_matprt.f — Source: benchmarks/NASTRAN-95/source/mis/matprt.f
C Siege cycle: matprt  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Two bugs:
C 1. ENTRY body references label via goto in the shared trailing
C    body, but label is defined before the ENTRY point.
C 2. Alt-return label stubs emit MESAGE with name.data() but 'name'
C    is not declared in the subroutine.
      SUBROUTINE SUB (*)
      GOTO 110
110   CONTINUE
120   RETURN 1
      ENTRY ENT
      if (1.eq.2) GOTO 120
      GOTO 110
      END

      PROGRAM MAIN
      CALL SUB (*10)
      PRINT *, 'PASS'
      STOP
10    PRINT *, 'FAIL'
      END
