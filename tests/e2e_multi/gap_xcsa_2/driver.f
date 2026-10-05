C gap_xcsa_2 — cross-file COMMON type mismatch
C Source: benchmarks/NASTRAN-95/source/mis/xcsa.f
C Prod cycle: xcsa  Failure: CRASHED D01-00-0A
C
C Pattern: main.f has IMPLICIT INTEGER (A-Z) which makes ZCOM in
C COMMON /BLANK/ an INTEGER.  subs.f has no IMPLICIT INTEGER so
C ZCOM defaults to REAL.  alforce processes each file independently
C and generates different types for the same COMMON variable,
C causing output discrepancy.
C
C ifort:     OK (both files agree on COMMON layout)
C alforce:   FAIL (C++ produces different output due to type mismatch)
      PROGRAM GAP_XCSA_2
      CALL XCSA_WRITER
      CALL XCSA_READER
      END
