C gap_contains_ext_proc_call — Fortran-only stub for the LAPACK routine
C DSBTRD called by main.f's CONTAINS internal subroutine.  Kept OUT of
C f2c_convert.txt so deepf2c sees the call as external (fallback forward
C declarations); the native Fortran object provides the symbol for both the
C Fortran reference exe and the C++ exe (which never links because main.cpp
C fails to compile).
      SUBROUTINE DSBTRD(VECT, UPLO, N, KD, AB, LDAB, D, E, Q, LDQ,
     1                 WORK, INFO)
      CHARACTER VECT, UPLO
      INTEGER N, KD, LDAB, LDQ, INFO
      REAL*8 AB(LDAB, *), D(*), E(*), Q(LDQ, *), WORK(*)
      INTEGER I
      DO I = 1, N
         D(I) = AB(KD+1, I)
      ENDDO
      DO I = 1, N-1
         E(I) = AB(KD, I+1)
      ENDDO
      INFO = 0
      RETURN
      END
