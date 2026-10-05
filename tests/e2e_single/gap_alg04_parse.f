C gap_alg04_parse.f -- Source: benchmarks/NASTRAN-95/source/mis/alg04.f
C ifort:       OK (compile & run)
C alforce:     FAIL (parse: parser produces 0 units when a function
C                call argument is (expr)*literal, e.g. FOO(X,(A+B)*.5))
      PROGRAM GAP_ALG04_PARSE
      PRINT *, FOO(1.0, (2.0 + 3.0) * 0.5)
      END
      REAL FUNCTION FOO(A, B)
      FOO = A + B
      RETURN
      END

