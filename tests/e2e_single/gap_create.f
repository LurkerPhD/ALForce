C gap_create.f — source: benchmarks/NASTRAN-95/source/mis/create.f
C Prod cycle: baseline  Failure: BUILD_FAIL
C   create.cpp:108:17: error: expected unqualified-id before 'new'
C   f2c_integer new = {0};
C Fortran: passes (compiles and runs)
C deepf2c: fails (generated C++ emits bare C++ keyword 'new' as identifier)
C
C Root cause: src/lowering/equiv_hir.py emit_equiv_aliases (~line 990)
C declares an implicitly-typed EQUIVALENCE primary with the RAW lowercased
C Fortran name (primary_low) instead of safe_ident() — so COMMON member
C NEW (a C++ keyword) becomes `f2c_integer new = {0};` and g++ rejects it.
      PROGRAM GAP_CREATE
      COMMON /BLANK/ NEW
      EQUIVALENCE (NEW,NEWOES)
      NEWOES = 7
      PRINT *, 'NEWOES=', NEWOES
      END
