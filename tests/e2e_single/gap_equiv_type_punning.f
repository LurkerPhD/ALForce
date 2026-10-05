C gap_equiv_type_punning.f — Source: benchmarks/NASTRAN-95/source/mis/alg02.f
C ifort:     OK (compile & run)
C alforce:   FAIL (build: EQUIVALENCE between different types generates
C                    invalid pointer cast for 2D arrays)
C
C Issue: When a REAL COMMON 2D array (H(21,30)) is EQUIVALENCEd to an
C        INTEGER local DIMENSION 2D array (II(21,30)), the generator
C        emits: f2c_integer* ii = &h[...]; which fails because
C        f2c_real* cannot convert to f2c_integer* without reinterpret_cast.
      PROGRAM GAP_EQUIV_TYPE_PUNNING
      DIMENSION II(5, 3)
      COMMON /BLOCK/ H(5, 3)
      EQUIVALENCE (H(1,1), II(1,1))
      H(1,1) = 3.14
      PRINT *, II(1,1)
      END
