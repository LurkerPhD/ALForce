C gap_type_array_assign.f -- source: benchmarks/NASTRAN-95/source/mis/sgen.f
C EDD cycle: sgen  failure: BUILD_FAIL (bisect 20260805)
C
C A variable named TYPE used as an array on the LHS of an assignment:
C   INTEGER TYPE(2), MPCS(2)
C   TYPE(1) = MPCS(1)
C   TYPE(2) = MPCS(2)
C The parser treats `TYPE(...)` as a derived-type TYPE statement and
C mangles the assignment, emitting placeholder labels → 'duplicate
C label label_1' / 'label_2' in the generated function.
C
C Expected (Fortran): prints the two values.
      PROGRAM GAP_MAIN
      INTEGER TYPE(2), MPCS(2)
      MPCS(1) = 11
      MPCS(2) = 22
      TYPE(1) = MPCS(1)
      TYPE(2) = MPCS(2)
      PRINT *, TYPE(1), TYPE(2)
      END
