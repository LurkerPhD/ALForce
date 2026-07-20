      PROGRAM GAP_OPTPR2
C Source: benchmarks/NASTRAN-95/source/mis/optpr2.f
C Prod cycle: optpr2  Failure: CRASHED D01-16-1A (0.4s) SIGSEGV
C
C Root cause: PARM(8) appears in TWO EQUIVALENCE groups:
C (Y(1), IY(1), PARM(8)) local-to-local and (CORE(1), MAX, PARM(1))
C COMMON-based.  Merge redirects PARM to COMMON, so Y(1) never gets
C expanded to cover PARM(8)'s span.  iy = (int*)y.data() → iy[7]
C writes 28 bytes past Y's 4-byte allocation.
      DIMENSION Y(1), IY(1), PARM(8)
      COMMON /MYCOM/ CORE(10)
      EQUIVALENCE (Y(1), IY(1), PARM(8))
      EQUIVALENCE (CORE(1), PARM(1))
      IY(8) = 42
      IF (IY(8) .EQ. 42) PRINT *, 'PASS'
      IF (IY(8) .NE. 42) PRINT *, 'FAIL'
      END
