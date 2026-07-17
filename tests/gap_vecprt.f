C gap_wh_vecprt.f — Source: benchmarks/NASTRAN-95/source/mis/vecprt.f
C Prod cycle: vecprt  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Root cause: codegen's _emit_subroutine_entry Path B (no-param entry
C with self-contained body) emits `return _f2c_alt_ret;` at line 7736
C for entries with alternate returns, but does NOT declare the
C `_f2c_alt_ret` variable. The declaration only exists in Path C
C (param-having entries, line 7957). Fix: add `_f2c_alt_ret = 0;`
C declaration in Path B when entry has alternate returns.
C
C Triggered by: SUBROUTINE with alt returns + ENTRY with alt returns
C + ASSIGN/assigned-GOTO in the entry path. The assigned GOTO's
C allowed_labels (60, 110) are not captured by the referenced_labels
C check (only target_label is checked), so Path B is taken instead of
C the flag-dispatch Path A, exposing the missing declaration.
      PROGRAM GAP_WH_VECPRT 
      CALL VECPRT (*10, *20, 1)
      PRINT *, 'normal return'
      STOP
   10 PRINT *, 'alt return 1'
      STOP
   20 PRINT *, 'alt return 2'
      STOP
      END

      SUBROUTINE VECPRT (*,*,N)
      INTEGER TRA, A(1)
      A(1) = 42
      IF (N .EQ. 0) RETURN 1
      ASSIGN 100 TO TRA
      PRINT *, 'MAIN: label 100'
      GO TO TRA, (100, 200)
  100 RETURN
  170 RETURN 1
  180 RETURN 2
C
      ENTRY PRTVEC (*,*)
      GO TO TRA, (100, 200)
  200 PRINT *, 'ENTRY: label 200'
      END
