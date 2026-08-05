C bufchk_lib.f -- source: benchmarks/NASTRAN-95/source/mds/bufchk.f
C EDD cycle: baseline failure: BUILD_FAIL (20260806)
C
C BUFCHK defines LSHIFT/RSHIFT as STATEMENT FUNCTIONS:
C     LSHIFT(K,J) = ISHFT(K, J)
C     RSHIFT(K,J) = ISHFT(K,-J)
C StatementFunctionPass records these names in the GLOBAL stmt_func_names
C set and marks the GLOBAL symbol is_stmt_func=True.  Every other unit
C calling LSHIFT/RSHIFT (asdmap.f, autosv.f, autock.f, ...) then lowers
C the call as a bare `rshift(...)` / `lshift(...)` (no F2C_ABI_PROC wrap,
C args unwrapped) → 'rshift' was not declared in this scope (BUILD_FAIL).
C
C Expected (Fortran): RSHIFT(1048575,10)=1023, LSHIFT(1,10)=1024.
      SUBROUTINE BUFCHK_LIB
      IMPLICIT INTEGER (A-Z)
      LSHIFT(K,J) = ISHFT(K, J)
      RSHIFT(K,J) = ISHFT(K,-J)
      I = RSHIFT(1048575, 10)
      J = LSHIFT(1, 10)
      PRINT *, I, J
      END
