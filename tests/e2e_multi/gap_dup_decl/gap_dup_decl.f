      PROGRAM GAP_DUP_DECL_MAIN
C     Test driver for gap_dup_decl — the real bug is in the
C     subroutine library (gap_dup_decl_lib.f).
C
C     This main program just calls the subroutine; alforce
C     compilation fails on the library file due to conflicting
C     declarations of COMMON variables in ENTRY functions.
C
      CALL GAP_DUP_DECL (1.0)
      CALL GAP_DUP_SUB (2.0)
      END
