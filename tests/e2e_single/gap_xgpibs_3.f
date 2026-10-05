C gap_xgpibs_3 — EQUIVALENCE chain through a shared variable
C Source: benchmarks/NASTRAN-95/source/mis/xgpibs.f
C Prod cycle: xgpibs  Failure: CRASHED D01-00-0A (3.5s)
C Root cause: Two EQUIVALENCE groups chain through a shared variable:
C   (A(1), OS(1)) and (B(1), OS(2))
C This means B(1) = A(2).  alforce generates B as a full alias of A
C (offset 0) instead of offset 1, corrupting all subsequent operations.
      PROGRAM GAP_XGPIBS_3
      DIMENSION A(10), B(10), OS(3)
      EQUIVALENCE (A(1), OS(1))
      EQUIVALENCE (B(1), OS(2))
C B(1) should be at the same location as A(2) via OS bridging
      A(1) = 100
      A(2) = 200
      A(3) = 300
      PRINT *, 'A(1)=', A(1), ' A(2)=', A(2), ' A(3)=', A(3)
      PRINT *, 'B(1)=', B(1), ' B(2)=', B(2)
      PRINT *, 'OS(1)=', OS(1), ' OS(2)=', OS(2)
C Since A(2) = B(1), B(1) should be 200
      IF (B(1) .EQ. 200 .AND. B(2) .EQ. 300) THEN
        PRINT *, 'PASS: gap_xgpibs_3'
      ELSE
        PRINT *, 'FAIL: offset mismatch'
      ENDIF
      END
