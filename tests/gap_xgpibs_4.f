C gap_xgpibs_4 — EQUIVALENCE chain through COMMON bridge (same structure as xgpibs.f)
C Source: benchmarks/NASTRAN-95/source/mis/xgpibs.f
C Prod cycle: xgpibs  Failure: CRASHED D01-00-0A (3.4s)
C Root cause: Multiple EQUIVALENCE groups where OS bridges COMMON CORE
C and local OPNCOR.  Processing order (OPNCOR→OS then CORE→OS) leaves
C OPNCOR at offset 0 instead of +1 from CORE.
      PROGRAM GAP_XGPIBS_4
      IMPLICIT INTEGER (A-Z)
      DIMENSION XSYS(100)
      DIMENSION OPNCOR(5), OS(2)
      COMMON /ZZZZZZ/ CORE(10)
      EQUIVALENCE (XSYS(2), OPTAP)
      EQUIVALENCE (XSYS(9), NLPP)
      EQUIVALENCE (XSYS(12), NLINES)
      EQUIVALENCE (XSYS(4), INTAP)
      EQUIVALENCE (OPNCOR(1), OS(2))
      EQUIVALENCE (CORE(1), OS(1))
      CORE(1) = 100
      CORE(2) = 200
      PRINT *, 'CORE(1)=', CORE(1), ' CORE(2)=', CORE(2)
      PRINT *, 'OPNCOR(1)=', OPNCOR(1)
      IF (OPNCOR(1) .EQ. 200) THEN
        PRINT *, 'PASS: gap_xgpibs_4'
      ELSE
        PRINT *, 'FAIL: offset', OPNCOR(1)
      ENDIF
      END
