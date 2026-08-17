C gap_char_arg_call_count — Fortran-only stub for DPBTRF.
C Kept OUT of f2c_convert.txt so deepf2c sees the call as external
C (fallback forward declaration); the native Fortran object provides the
C symbol for both the Fortran reference exe and the would-be C++ exe.
      SUBROUTINE DPBTRF(UPLO, N, KD, AB, LDAB, INFO)
      CHARACTER UPLO
      INTEGER N, KD, LDAB, INFO
      REAL*8 AB(LDAB, *)
      INFO = 0
      PRINT *, 'DPBTRF called N=', N
      RETURN
      END
