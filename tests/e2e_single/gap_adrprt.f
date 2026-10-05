C gap_adrprt.f - Source: benchmarks/NASTRAN-95/source/mis/adrprt.f
C Production cycle: mis/adrprt   Failure: BUILD_FAIL (generated C++ does not COMPILE)
C Fortran:   passes (compiles and runs, exit 0)
C alforce:   fails (generated C++ references undeclared _f2c_assign_iret)
C
C Root cause: ASSIGN/assigned-GOTO statements nested inside a DO loop are
C lowered to assignments on the tracking variables _f2c_assign_<var>
C (src/lowering/stmt_hir.py), but the ASSIGN pre-scan in
C src/passes/lower_to_cppir.py only walks the top-level body (hu.body)
C and never recurses into loop/IF bodies.  flow_analysis.py already
C collects these targets recursively, so the pre-scan set stays empty
C and no `_f2c_assign_iret` declaration is emitted ->
C "'_f2c_assign_iret' was not declared in this scope".
C
C adrprt.f has every ASSIGN inside DO 300 / DO 240, which is why its
C translation failed to compile.
      PROGRAM GAP_ADRPRT
      INTEGER IRET, L
      DO 100 K = 1, 3
         ASSIGN 140 TO IRET
         L = 0
         GO TO 181
  140    L = L + 1
         IF (L .GE. 2) GO TO 100
  181    GO TO IRET, (140,181)
  100 CONTINUE
      PRINT *, 'DONE'
      END
