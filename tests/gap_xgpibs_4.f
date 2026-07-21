C gap_xgpibs_4 — OPNCOR(1)=OS(2)=CORE(2) with same group structure as xgpibs.f
C Source: benchmarks/NASTRAN-95/source/mis/xgpibs.f
C Prod cycle: xgpibs  Failure: CRASHED D01-00-0A (3.5s)
C Root cause: EQUIVALENCE groups processed in declaration order.
C Group A (OPNCOR,OS) before Group B (CORE,OS).  At Group A time,
C OS is not yet in equiv_map, so OPNCOR→OS→CORE chain is missed.
      PROGRAM GAP_XGPIBS_4
      IMPLICIT INTEGER (A-Z)
      COMMON /ZZZZZZ/ CORE(10)
      DIMENSION OPNCOR(5), LNKSPC(1), OPBUFF(1), OS(2), UTILTY(1)
      EQUIVALENCE (OPNCOR(1), LNKSPC(1), OPBUFF(1), OS(2), UTILTY(1))
      EQUIVALENCE (CORE(1), OS(1))
C Correct: CORE(1)=OS(1), OS(2)=OPNCOR(1) → OPNCOR(1)=CORE(2)
      CORE(1) = 111
      CORE(2) = 222
      IF (OPNCOR(1) .EQ. 222) THEN
        PRINT *, 'PASS: gap_xgpibs_4'
      ELSE
        PRINT *, 'FAIL:', OPNCOR(1), 'exp 222'
      ENDIF
      END
