C gap_xgpibs_4 — EQUIV chain: local group + COMMON group via OS bridge
C Source: benchmarks/NASTRAN-95/source/mis/xgpibs.f
C Prod cycle: xgpibs  Failure: CRASHED D01-00-0A (3.5s)
C Root cause: Two EQUIV groups share OS bridge. Group A is local-to-local
C (OPNCOR, OS). Group B is COMMON-based (CORE, OS).  _collect_equiv_info
C processes groups sequentially: Group A before Group B. When A runs,
C the chaining loop sees no prior mapping for OS, so OPNCOR→OS→CORE
C transit is missed. fix: gap_xgpibs_3 added per-group chaining but only
C for COMMON-based bases (cb in common_names).  Since Group A's base
C (OPNCOR) is local, not COMMON, the chaining skips it -> OPNCOR aliases
C CORE(1) instead of CORE(2).  This cascades through KORSZ(OPNCOR) LOC-
C based buffer computation -> wrong LOPNCR/UTLTOP -> write past CORE end.
      PROGRAM GAP_XGPIBS_4
      IMPLICIT INTEGER (A-Z)
      DIMENSION OPNCOR(5), OS(2)
      COMMON /ZZZZZZ/ CORE(10)
      EQUIVALENCE (OPNCOR(1), OS(2))
      EQUIVALENCE (CORE(1), OS(1))
      CORE(1)=111; CORE(2)=222; OPNCOR(1)=777
      IF (CORE(1).EQ.111 .AND. CORE(2).EQ.777) THEN
        PRINT *,'PASS: gap_xgpibs_4'
      ELSE
        PRINT *,'FAIL'
      ENDIF
      END
