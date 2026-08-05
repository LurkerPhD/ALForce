C gap_baseline.f -- source: benchmarks/NASTRAN-95/source/mis/asdmap.f
C EDD cycle: baseline failure: BUILD_FAIL (20260806)
C
C Caller of LSHIFT/RSHIFT (EXTERNAL, implemented as ENTRY in mapfns.f).
C bufchk_lib.f defines the same names as STATEMENT FUNCTIONS — that
C definition globally marks the symbols, so this assignment-statement
C call is emitted as bare `rshift(...)`/`lshift(...)` instead of
C F2C_ABI_PROC(...) → 'rshift' was not declared in this scope
C (BUILD_FAIL).  Same shape as asdmap.f:150 I6777 = RSHIFT(COMPLF(0),1),
C autosv.f:31 OSCAR(OSPNT+2) = 4 + LSHIFT(8,16).
C
C Expected (Fortran): RSHIFT(1048575,10)=1023, LSHIFT(1,10)=1024.
      PROGRAM GAP_BASELINE
      EXTERNAL RSHIFT, LSHIFT
      INTEGER RSHIFT, LSHIFT
      INTEGER I, J
      I = RSHIFT(1048575, 10)
      J = LSHIFT(1, 10)
      PRINT *, I, J
      END
