C gap_amgt1t_amgt1t.f — Source: benchmarks/NASTRAN-95/source/mis/amgt1t.f
C NEEDS_FNO_AUTOMATIC — reproduces the production (edd-loop) flag combo:
C the 3-file interaction only triggers under -fno-automatic.
C The FAILING unit: declares a LOCAL ARRAY F1(3) via DIMENSION and uses it
C (F1(I) = S1(I), F1(1) = DATA(1)).  deepf2c drops the generated
C `f2c::arr<f2c_real> f1(3)` declaration, so g++ reports BUILD_FAIL:
C     error: 'f1' was not declared in this scope; did you mean 's1'?
C
C Root cause (for TDD): with -fno-automatic, SaveParamPass marks local
C variables is_save through the merged flat symbol view
C (ctx.global_symbols.items()).  When a THIRD unit alphabetically later
C than this one also declares F1(3) (gap_amgt1t_apdb2a.f), the merged
C view resolves F1 to that unit's symbol, so THIS unit's F1 is never
C hoisted to file scope and stays a function-body local declaration.
C LowerToCppIRPass then removes every function-body CppVarDecl whose name
C is in ctx.stmt_func_names (populated by the statement function F1 in
C gap_amgt1t_alg13.f) — the local f1 declaration is deleted → BUILD_FAIL.
      SUBROUTINE AMGT1T (NSTNS)
      INTEGER NSTNS
      DIMENSION F1(3),S1(3),DATA(3)
      DO 12 I = 1,3
      S1(I) = I
 12   F1(I) = S1(I)
      F1(1) = DATA(1)
      PRINT *, 'AMGT1T-F1=', F1(1), F1(2), F1(3)
      RETURN
      END
