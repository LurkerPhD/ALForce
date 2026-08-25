C gap_char_arg_call_count_variant — Fortran-only stub for DSUB.
C Kept OUT of f2c_convert.txt so deepf2c sees the call as external
C (fallback forward declaration); the native Fortran object provides the
C symbol for both the Fortran reference exe and the would-be C++ exe.
      SUBROUTINE DSUB(UPLO, N, INFO)
      CHARACTER*(*) UPLO
      INTEGER N, INFO
      INFO = 0
      PRINT *, 'DSUB called N=', N
      RETURN
      END
