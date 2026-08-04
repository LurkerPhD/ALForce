C gap_ais/gap_ais.f — the victim unit: local variable DKL
C Source: benchmarks/NASTRAN-95/source/mis/ais.f
C
C AIS declares DKL as a local DOUBLE PRECISION variable and uses it
C (DKL = DKL + GKL).  In the NASTRAN project, another file (triaad.f)
C calls DKL(...) as a FUNCTION.  deepf2c's _lower_hir_decl guard
C   if vname in ctx.all_call_targets: continue
C uses ctx.all_call_targets, which is accumulated across ALL units of
C the whole project, not just the current unit.  So the local
C declaration of DKL is dropped here, and the generated C++ fails to
C compile with "'dkl' was not declared in this scope".
C
C Root cause: stmt_hir.py `_lower_hir_decl` — the all_call_targets
C guard is project-wide but the comment says "in this unit".  The fix
C should scope the guard to the current unit's own call targets.
C
C gfortran: OK (compiles with driver.f, gap_dkl.f, gap_call.f)
C deepf2c:  FAIL (BUILD_FAIL — 'dkl' was not declared in this scope)
C
      REAL FUNCTION AIS (NP,I,L,RR,ZZ)
      DOUBLE PRECISION DKL, GKL, ZERO, R(4)
      DIMENSION RR(4),ZZ(4)
      DATA ZERO / 0.0D0 /
      DKL = ZERO
      GKL = ZERO
      DKL = DKL + GKL
      AIS = DKL
      RETURN
      END
