C gap_quad4d_2.f — source: benchmarks/NASTRAN-95/source/mis/quad4d.f
C Prod cycle: baseline  Failure: BUILD_FAIL
C   quad4d.cpp:403:18: error: expected unqualified-id before 'int'
C   f2c_integer& int = *reinterpret_cast<f2c_integer*>(...&est...)
C   (same error in quad4s.cpp:403 and squd41.cpp:301)
C Fortran: passes (compiles and runs)
C alforce: fails (EQUIVALENCE bridge alias emitted with the RAW name
C          'int' instead of safe_ident -> C++ keyword in output)
C
C Root cause: src/lowering/equiv_hir.py emit_equiv_aliases post-loop
C (~line 1839) re-emits the bridge primary's reference alias using the
C raw lowercased name (_primary_low) instead of safe_ident().  The
C dedup check `_primary_low in _redeclared_names` compares the raw name
C against safe names, so it never matches and the alias is emitted a
C second time (once as 'int_' from the bridge pre-emit, once as raw
C 'int' here).  NEST appears in two EQUIVALENCE groups so it bridges
C (EST(1),NEST(1)) and (INT,NEST(25)); INT is the bridged primary.
      PROGRAM GAPQUAD
      INTEGER         NEST(45)
      COMMON /EMGEST/ EST(45)
      EQUIVALENCE     (EST(1),NEST(1)), (INT,NEST(25))
      INT = 5
      PRINT *, INT
      END
