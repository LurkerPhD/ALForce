C gap_stmt_func_lambda.f — Source: benchmarks/NASTRAN-95/source/mis/alg13.f
C ifort:     OK (compile & run)
C deepf2c:   FAIL (build: statement-function lambda capture misses
C                    enclosing-scope variables)
C
C Issue: Fortran statement functions referencing local variables are
C        translated to C++ lambdas with empty capture []. Non-static
C        local variables referenced inside the lambda are not captured,
C        causing "error: 'xx' is not captured".
      PROGRAM GAP_STMT_FUNC_LAMBDA
      SQ = 0.5
      XD = 2.0
      F1(A) = A * EXP(1.0 - A * SQ) * SQ
      PRINT *, F1(1.0)
      END
