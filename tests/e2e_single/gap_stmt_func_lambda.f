C gap_stmt_func_lambda.f -- Source: benchmarks/NASTRAN-95/source/mis/alg13.f
C ifort:     OK (compile & run)
C alforce:   FAIL (build: statement-function lambda captures no
C                    enclosing-scope variables)
C
C Issue: Statement functions referencing subroutine parameters
C (assumed-size arrays) are translated to C++ lambdas with empty
C capture []. The local array variable is not captured, causing
C C++ compile error 'xx is not captured'.
      PROGRAM GAP_STMT_FUNC_LAMBDA
      DIMENSION A(1)
      A(1) = 0.5
      CALL SUB(A)
      END
      SUBROUTINE SUB(X)
      DIMENSION X(*)
      F1(A) = A * EXP(1.0 - A * X(1)) * X(1)
      PRINT *, F1(1.0)
      END
