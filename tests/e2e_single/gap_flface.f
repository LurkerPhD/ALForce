C gap_flface — DO-loop variable named IF (C++ keyword) is declared with the
C raw name while references use the renamed 'if_' — generated C++ does not
C compile
C Source: benchmarks/NASTRAN-95/source/mis/flface.f
C Prod cycle: baseline (dschk)  Failure: BUILD_FAIL
C   flface.cpp:214:17: error: expected unqualified-id before 'if'
C     f2c_integer if;
C     for (if = 1; if_ <= nf; ++if) { ... }
C
C Root cause: the loop variable IF collides with the C++ keyword 'if'.
C decl_resolution.py renames its cpp_name to 'if_' and references lower to
C 'if_', but the DO-loop lowering re-declares the variable in the function
C body using the raw Fortran name ('f2c_integer if;') and initializes/
C increments the loop with the raw name too — a syntax/undeclared-identifier
C mix.  The NASTRAN baseline build stops at mis/dschk.cpp first, but
C flface.cpp is the next failing unit in build order; the PASS set contains
C ~46 units whose generated .cpp fail to compile (rename-incomplete paths,
C lost GOTO labels, unexpanded INCLUDE PARAMETERs, C library name clashes).
C
C e2e semantics: loop IF=1..NF prints each value (driver calls with NF=3).
C Current pipeline: g++ rejects the generated .cpp.
      SUBROUTINE GAPFLFACE(NF)
      DO 100 IF = 1, NF
      WRITE(6,*) IF
  100 CONTINUE
      END
      PROGRAM GAPFLFACE_DRV
      CALL GAPFLFACE(3)
      END
