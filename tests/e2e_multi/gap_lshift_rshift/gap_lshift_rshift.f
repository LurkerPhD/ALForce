C gap_lshift_rshift.f -- source: benchmarks/NASTRAN-95/source/mis/delete.f
C EDD cycle: delete  failure: BUILD_FAIL (bisect 20260805)
C
C NASTRAN declares LSHIFT/RSHIFT as EXTERNAL bit functions defined in
C mapfns.f (FUNCTION + ENTRY). In the full-project conversion these
C were emitted as bare calls `rshift(..., 10)` with the literal arg
C unwrapped → 'rshift' was not declared in this scope.
C
C Expected (Fortran): RSHIFT(1048575,10)=1023, LSHIFT(1,10)=1024.
      PROGRAM GAP_MAIN
      EXTERNAL RSHIFT, LSHIFT
      INTEGER RSHIFT, LSHIFT
      PRINT *, RSHIFT(1048575, 10)
      PRINT *, LSHIFT(1, 10)
      END
