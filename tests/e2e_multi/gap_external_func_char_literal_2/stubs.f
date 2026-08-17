C gap_external_func_char_literal_2 — Fortran-only stub for DLAMCH.
C Kept OUT of f2c_convert.txt so deepf2c sees the call as external
C (fallback forward declaration); the native Fortran object provides the
C DLAMCH_ symbol for both the Fortran reference exe and the would-be C++ exe.
      DOUBLE PRECISION FUNCTION DLAMCH(CMACH)
      CHARACTER CMACH
      DLAMCH = 1.0D-300
      RETURN
      END
