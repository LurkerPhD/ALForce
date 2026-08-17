C     gap_use_module_param_char — consumer subroutine (see mod.f90 header)
C     USE-imported module PARAMETER constant must be visible here; deepf2c
C     emits a bare identifier (cr13) with no declaration in subs.cpp.
      SUBROUTINE GAP_SUB
      USE GAP_MOD, ONLY: CR13
      IMPLICIT NONE
      WRITE (*,12345,ADVANCE='NO') 'OK', CR13
12345 FORMAT (A,A)
      WRITE (*,*)
      PRINT *, 'PASS'
      END
