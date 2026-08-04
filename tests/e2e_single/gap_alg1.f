C gap_alg1.f -- Source: benchmarks/NASTRAN-95/source/mis/alg1.f
C Production cycle: alg1   Failure: BUILD_FAIL
C
C Fortran:   PASS (compiles + runs, prints 2.0)
C deepf2c:   FAIL — generated C++ declares the COMMON /GAS/ member as
C            `gamma` but references it as `gamma_` (GAMMA collides with the
C            Fortran intrinsic GAMMA, so the symbol's cpp_name is gamma_).
C            g++: error: 'gamma_' was not declared in this scope
C Root cause: src/lowering/common_hir.py:build_common_bindings uses
C            safe_ident(mname) for the member decl instead of the symbol's
C            resolved cpp_name.
      PROGRAM GAP_ALG1
      COMMON /GAS/ GAMMA,ROJCP
      ROJCP = 0.5
      GAMMA = 1.0/(1.0-ROJCP)
      WRITE(*,*) GAMMA
      END
