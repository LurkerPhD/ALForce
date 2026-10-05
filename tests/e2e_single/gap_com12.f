C gap_wh_com12.f - Source: benchmarks/NASTRAN-95/source/mis/com12.f
C Prod cycle: com12  Failure: BUILD_FAIL
C Fortran: OK (compile & run)
C alforce: FAIL (BUILD_FAIL - goto crosses initialization of
C          f2c_integer i from DO loop in shared trailing body)
C
C Pattern: SUBROUTINE with ENTRY that has params. The ENTRY body is
C extracted up to the next labeled statement, leaving a shared trailing
C body with a DO loop. The entry body has a goto that jumps past the
C shared body, crossing the DO loop variable initialization.
      PROGRAM GAP_WH_COM12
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
  500 PRINT *, 'ALT RETURN'
      END
