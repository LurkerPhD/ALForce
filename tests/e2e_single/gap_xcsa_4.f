C gap_xcsa_4 — EQUIVALENCE extending beyond declared array bounds
C Source: benchmarks/NASTRAN-95/source/mis/xcsa.f
C Prod cycle: xcsa  Failure: CRASHED D01-00-0A
C Root cause: Fortran EQUIVALENCE can extend beyond array bounds.
C   DIMENSION SOLREC(6), SOLU(12)
C   EQUIVALENCE (SOLREC(5), SOLU(1))
C SOLU(12) maps to SOLREC(5..16) — 10 elements past SOLREC(6).
C In Fortran this works (COMMON/BSS). alforce generates a
C fixed-size solrec(6), so SOLU accesses beyond bounds → garbage.
      PROGRAM GAP_XCSA_4
      DIMENSION SOLREC(6), SOLU(12)
      EQUIVALENCE (SOLREC(5), SOLU(1))
      DATA SOLREC / 10, 20, 30, 40, 50, 60 /
C SOLU starts at SOLREC(5)=50
C SOLU(1) should be 50, SOLU(2) should be 60
C SOLU(3..12) extend beyond SOLREC(6) into whatever is adjacent
      PRINT *, 'SOLREC(1..6):', (SOLREC(I), I=1,6)
      PRINT *, 'SOLU(1): ', SOLU(1)
      PRINT *, 'SOLU(2): ', SOLU(2)
      PRINT *, 'SOLU(3): ', SOLU(3)
      PRINT *, 'SOLU(8): ', SOLU(8)
      PRINT *, 'SOLU(12):', SOLU(12)
C Verify the first 2 are correct (within bounds)
      IF (SOLU(1) .EQ. 50 .AND. SOLU(2) .EQ. 60) THEN
        PRINT *, 'PASS: gap_xcsa_4'
      ELSE
        PRINT *, 'FAIL'
      ENDIF
      END
