C gap_dschk_2 — EQUIVALENCE alias of a COMMON member whose name collides
C with a Fortran intrinsic (COUNT) references the raw name, so the
C generated C++ does not compile
C Source: benchmarks/NASTRAN-95/source/mis/dschk.f
C Prod cycle: baseline (dschk)  Failure: BUILD_FAIL
C   dschk.cpp:75:56: error: 'count' was not declared in this scope
C     f2c_integer& ni = *reinterpret_cast<f2c_integer*>(&count);
C
C Root cause: a variable that collides with a Fortran intrinsic name gets a
C trailing '_' cpp_name (decl_resolution.py: COUNT -> count_) and the COMMON
C bindings use it, but lowering/equiv_hir.py builds the EQUIVALENCE primary
C address from the raw Fortran name, so the alias references an identifier
C that is never declared anywhere in the generated .cpp.  C++ keywords are
C already handled via safe_ident() (mis/create.cpp emits '&new_' for a COMMON
C member named NEW), but intrinsic-name collisions bypass that path.
C
C e2e semantics: COUNT is a /BLANK/ COMMON member; NI is EQUIVALENCE-aliased
C to it.  COUNT = 5, then NI = NI + 1 must yield 6 6 on stdout.  The current
C pipeline generates '&count' and g++ rejects it (BUILD_FAIL); after a fix
C the alias must address the renamed binding (either '&count_' via
C common_ref::operator& or 'count_._ptr') and print 6 6.
      PROGRAM GAPDSCHK2
      INTEGER COUNT, NI
      COMMON /BLANK/ EPSIO, COUNT, BETA
      EQUIVALENCE (COUNT, NI)
      COUNT = 5
      NI = NI + 1
      WRITE(6,*) COUNT, NI
      END
