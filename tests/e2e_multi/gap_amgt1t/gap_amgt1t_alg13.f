C gap_amgt1t_alg13.f — Source: benchmarks/NASTRAN-95/source/mis/alg13.f
C Contains the STATEMENT FUNCTION  F1(A) = A*EXP(1.0-A*SQ)*SQ.
C deepf2c's StatementFunctionPass registers the name F1 into the
C project-wide ctx.stmt_func_names set, which is the trigger for the
C F1-array-declaration loss in gap_amgt1t_amgt1t.f.
      SUBROUTINE ALG13 (SQ)
      REAL SQ
      F1(A) = A*EXP(1.0-A*SQ)*SQ
      R = F1(1.0)
      PRINT *, 'ALG13-F1=', R
      RETURN
      END
