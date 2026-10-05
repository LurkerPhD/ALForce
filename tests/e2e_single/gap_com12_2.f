C gap_wh_com12_2.f - Source: benchmarks/NASTRAN-95/source/mis/com12.f
C Prod cycle: com12  Failure: BUILD_FAIL
C Fortran: OK (compile & run)
C alforce: FAIL (BUILD_FAIL - goto crosses DO loop variable init
C          in ENTRY shared trailing body)
C
C Pattern: SUBROUTINE with ENTRY. ENTRY body contains unconditional
C GO TO that jumps past a label. After the label is a DO loop that
C goes into the shared trailing body. Codegen places DO loop variable
C declaration at start of shared body. The GO TO jumps past it.
C Mirrors com12.f: IF(SCRFLG.EQ.0) GO TO 2005 crosses
C DO 2300 I=1,NCOL in the trailing body.
      PROGRAM GAP_WH_COM12_2
      REAL R
      CALL COM12(R)
      PRINT *, 'PASS'
      END
      SUBROUTINE COM12(RES)
      RES = 42
      RETURN
      ENTRY COMFIN(N)
      N = 1
      GO TO 500
   10 CONTINUE
      DO 100 I = 1, 5
  100 CONTINUE
      PRINT *, 'SHOULD NOT REACH'
      RETURN
  500 PRINT *, 'ALT'
      END
