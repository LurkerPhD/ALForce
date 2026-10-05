C gap_wh_ofp.f — Source: benchmarks/NASTRAN-95/source/mis/ofp.f
C Label on Declaration-with-dimension (REAL array element assignment
C misparsed as REAL type declaration with dimension).  When this
C Declaration is in the shared trailing body of an ENTRY function, the
C label is skipped (Declarations are omitted as "already emitted"),
C causing goto the label to be undefined.
C Fortran:   OK (compile & run)
C alforce:   FAIL (label used but not defined in ENTRY function)
      PROGRAM GAP_WH_OFP
      CALL OFPDMP(0)
      END
      SUBROUTINE OFP
      DIMENSION REAL(10), IMAG(5)
      GO TO 10
      ENTRY OFPDMP(IFLAG)
      IMAG(1) = 1
   10 K = 1
      GO TO 100
   20 K = K + 1
  100 REAL(K) = 42.0
      IMAG(K) = 99.0
      IF (K .LT. 2) GO TO 20
      PRINT *, 'PASS'
      RETURN
      END






