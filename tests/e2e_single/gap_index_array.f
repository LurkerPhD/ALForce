C gap_index_array.f -- Source: benchmarks/NASTRAN-95/source/mis/alg30.f
C ifort:       OK (compile & run)
C alforce:     FAIL (build: local array named INDEX conflicts with
C                intrinsic function INDEX -- generator emits
C                f2c::index(j) instead of index(j))
      PROGRAM GAP_INDEX_ARRAY
      DIMENSION INDEX(5)
      DO 100 J = 1, 5
      INDEX(J) = J * 10
  100 CONTINUE
      PRINT *, INDEX(3)
      END
