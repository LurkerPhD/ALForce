C gap_a82int - callee in a deep subdirectory
C Source: benchmarks/NASTRAN-95/source/mis/na12if.f (reduced)
C CODEGEN_CHECK
      SUBROUTINE NA12IF (A, N, INT)
      REAL A(2)
      INTEGER N, INT
      INT = N
      RETURN
      END
