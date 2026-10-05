C gap_wh_xfldef.f — Source: benchmarks/NASTRAN-95/source/mis/xfldef.f
C Prod cycle: xfldef  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C alforce:   FAIL (BUILD_FAIL - "expected unqualified-id before '=' token")
C
C Root cause: statement functions AND(I,J) and OR(I,J) alias the
C EXTERNAL functions ANDF/ORF. alforce generates the statement
C functions as C++ lambdas with names "and" and "or" — both are
C C++ reserved keywords, causing "expected unqualified-id before
C '=' token" compilation errors.
C
C Fix: in _safe_ident or the statement function emitter, rename
C identifiers that collide with C++ reserved keywords (e.g.,
C "and" → "_and", "or" → "_or").
      PROGRAM GAP_WH_XFDEF
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF, ORF
      INTEGER ANDF, ORF
      AND(I,J) = ANDF(I,J)
      OR(I,J) = ORF(I,J)
      A = AND(1, 0)
      B = OR(0, 1)
      PRINT *, 'A=', A, 'B=', B
      END

      INTEGER FUNCTION ANDF(X, Y)
      INTEGER X, Y
      ANDF = X * Y
      END

      INTEGER FUNCTION ORF(X, Y)
      INTEGER X, Y
      ORF = X * Y
      END
