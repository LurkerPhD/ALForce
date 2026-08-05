C gap_vecprt_2.f — source: benchmarks/NASTRAN-95/source/mis/vecprt.f
C Prod cycle: baseline  Failure: BUILD_FAIL
C   vecprt.cpp:180: error: conflicting declaration 'f2c_integer count_'
C     (previous: 'f2c::common_ref<f2c_integer> count_' at line 176,
C      inside prtvec_, an ENTRY of VECPRT)
C   Same pattern: sswtch.cpp:74 (switch_var), page.cpp:153 (date_),
C   mapfns.cpp:12 (and_), na12if.cpp:23 (i), rand2.cpp:705 (itb1) —
C   every conflicting-declaration stem has an ENTRY point referencing a
C   COMMON member whose cpp_name differs from the Fortran name.
C Fortran: passes (compiles and runs, prints COUNT_AFTER= 7)
C deepf2c: fails (ENTRY function declares the COMMON member twice:
C   once via the F2C_COMMON binding, once as a local CppVarDecl)
C
C Root cause: the main path (lower_to_cppir.py ~line 1206) removes
C body CppVarDecls whose names overlap COMMON bindings, but
C src/lowering/entry_hir.py lower_entry emits entry-local declarations
C (unit_implicit / inherited decls) without that COMMON-member
C exclusion — so the ENTRY function gets both the common_ref and a
C duplicate local 'f2c_integer count_ = {0}' in the same scope.
C COUNT is a Fortran intrinsic so its cpp_name is count_ (the same
C collision pattern as SWITCH->switch_var, DATE->date_, AND->and_).
      SUBROUTINE GAPVEC (PX,NX,A,OX)
      INTEGER COUNT
      COMMON /SYSTEM/ COUNT
      COUNT = 5
      COUNT = COUNT + 1
      RETURN
      ENTRY PRTVEC ()
      COUNT = COUNT + 1
      END
      PROGRAM MAIN
      INTEGER COUNT
      COMMON /SYSTEM/ COUNT
      CALL GAPVEC (1.0,1,1.0,1.0)
      CALL PRTVEC ()
      PRINT *, 'COUNT_AFTER=', COUNT
      END
